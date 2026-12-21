import Foundation
import CoreImage
import Combine

struct LoginChallenge: Sendable {
    let key, payload: String
}

enum LoginPoll: Sendable {
    case waiting, scanned, expired, confirmed([SessionCookie], BilibiliLoginMeta? = nil)
}

@MainActor
public final class LoginCode: ObservableObject {
    public enum Phase { case requesting, requestFailed, waiting, scanned, expired, saved, failed, cancelled }
    public let mode: BilibiliLoginMode
    @Published public private(set) var phase = Phase.requesting
    @Published public private(set) var image: CGImage?
    private let accounts: SiteAccounts
    private let auth: (any AuthTransport)?
    private let generate: (() async throws -> LoginChallenge)?
    private let poll: ((String) async throws -> LoginPoll)?
    private let pause: () async throws -> Void
    private let now: () -> Duration
    private var worker: Task<Void, Never>?
    private var activeSession: (any BilibiliQRSession)?
    private var operation: AccountOperation?

    public convenience init(accounts: SiteAccounts, mode: BilibiliLoginMode = .tv) {
        self.init(accounts: accounts, mode: mode, auth: accounts.authTransport)
    }

    init(
        accounts: SiteAccounts,
        mode: BilibiliLoginMode = .tv,
        auth: (any AuthTransport)?,
        pause: @escaping () async throws -> Void = { try await Task.sleep(for: .seconds(2)) },
        now: (() -> Duration)? = nil
    ) {
        self.accounts = accounts
        self.mode = mode
        self.auth = auth
        if auth == nil && mode == .web {
            self.generate = LoginService.generate
            self.poll = LoginService.poll
        } else {
            self.generate = nil
            self.poll = nil
        }
        self.pause = pause
        let start = ContinuousClock.now
        self.now = now ?? { ContinuousClock.now - start }
    }

    init(
        accounts: SiteAccounts,
        mode: BilibiliLoginMode = .web,
        generate: @escaping () async throws -> LoginChallenge,
        poll: @escaping (String) async throws -> LoginPoll,
        pause: @escaping () async throws -> Void = { try await Task.sleep(for: .seconds(2)) },
        now: (() -> Duration)? = nil
    ) {
        self.accounts = accounts
        self.mode = mode
        self.auth = nil
        self.generate = generate
        self.poll = poll
        self.pause = pause
        let start = ContinuousClock.now
        self.now = now ?? { ContinuousClock.now - start }
    }

    public func cancel() {
        worker?.cancel()
        worker = nil
        if let session = activeSession {
            activeSession = nil
            Task { await session.cancel() }
        }
        if let operation { Task { await accounts.cancel(operation) } }
        operation = nil
        image = nil
        phase = .cancelled
    }

    @discardableResult
    public func start() -> Task<Void, Never> {
        cancel()
        phase = .requesting
        let task = Task {
            guard !Task.isCancelled, let op = await accounts.begin(.bilibili) else {
                if !Task.isCancelled { phase = .failed }
                return
            }
            guard !Task.isCancelled else { await accounts.cancel(op); return }
            operation = op
            let outcome = await run(op)
            await accounts.cancel(op)
            guard !Task.isCancelled else { return }
            image = nil
            operation = nil
            phase = outcome
            worker = nil
        }
        worker = task
        return task
    }

    private func run(_ op: AccountOperation) async -> Phase {
        var session: (any BilibiliQRSession)?
        defer {
            if let session {
                if activeSession as AnyObject? === session as AnyObject? {
                    activeSession = nil
                }
                Task { await session.cancel() }
            }
        }
        do {
            let challenge: LoginChallenge
            if let auth {
                let qr = auth.startBilibiliQR(mode: mode)
                session = qr
                activeSession = qr
                let seed = await accounts.storedCookiesForQRSeed(.bilibili)
                let raw = try await qr.generate(existingCookies: seed)
                challenge = try LoginService.validateChallenge(key: raw.key, payload: raw.payload, mode: mode)
            } else if let generate {
                challenge = try await generate()
            } else {
                return .requestFailed
            }
            try Task.checkCancellation()
            let deadline = now() + .seconds(180)
            guard let filter = CIFilter(name: "CIQRCodeGenerator", parameters: [
                "inputMessage": Data(challenge.payload.utf8), "inputCorrectionLevel": "M"
            ]), let code = filter.outputImage,
                  let qrImage = CIContext().createCGImage(code, from: code.extent) else { return .requestFailed }
            image = qrImage
            phase = .waiting
            while !Task.isCancelled {
                try await pause()
                try Task.checkCancellation()
                guard now() < deadline else { return .expired }
                let progress: LoginPoll
                if let session {
                    progress = try await session.poll()
                } else if let poll {
                    progress = try await poll(challenge.key)
                } else {
                    return .failed
                }
                try Task.checkCancellation()
                guard now() < deadline else { return .expired }
                switch progress {
                case .waiting: phase = .waiting
                case .scanned: phase = .scanned
                case .expired: return .expired
                case .confirmed(let cookies, let meta):
                    image = nil
                    let source: LoginSource = mode == .tv ? .biliTv : .biliWeb
                    let change = await accounts.complete(op, cookies: cookies, source: source, biliMeta: meta)
                    return change == .saved ? .saved : .failed
                }
            }
        } catch {
            return phase == .requesting ? .requestFailed : .failed
        }
        return .failed
    }
}
