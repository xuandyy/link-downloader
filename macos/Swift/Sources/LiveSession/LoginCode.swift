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
    private let makeSession: () -> (any BilibiliQRSession)?
    private let pause: () async throws -> Void
    private let now: () -> Duration
    private var worker: Task<Void, Never>?
    private var activeSession: (any BilibiliQRSession)?
    private var operation: AccountOperation?

    public convenience init(accounts: SiteAccounts, mode: BilibiliLoginMode = .tv) {
        self.init(accounts: accounts, mode: mode, auth: accounts.authTransport)
    }

    convenience init(
        accounts: SiteAccounts,
        mode: BilibiliLoginMode,
        auth: (any AuthTransport)?,
        pause: @escaping () async throws -> Void = { try await Task.sleep(for: .seconds(2)) }
    ) {
        self.init(accounts: accounts, mode: mode, makeSession: { auth?.startBilibiliQR(mode: mode) }, pause: pause)
    }

    init(
        accounts: SiteAccounts,
        mode: BilibiliLoginMode,
        makeSession: @escaping () -> (any BilibiliQRSession)?,
        pause: @escaping () async throws -> Void,
        now: (() -> Duration)? = nil
    ) {
        self.accounts = accounts
        self.mode = mode
        self.makeSession = makeSession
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
        guard let session = makeSession() else { return .requestFailed }
        activeSession = session
        defer {
            if activeSession as AnyObject? === session as AnyObject { activeSession = nil }
            Task { await session.cancel() }
        }
        do {
            let seed = await accounts.storedCookiesForQRSeed(.bilibili)
            try Task.checkCancellation()
            let raw = try await session.generate(existingCookies: seed)
            let challenge = try LoginService.validateChallenge(key: raw.key, payload: raw.payload, mode: mode)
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
                let progress = try await session.poll()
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
