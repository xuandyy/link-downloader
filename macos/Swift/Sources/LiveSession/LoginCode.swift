import Foundation
import CoreImage
import Combine

struct LoginChallenge {
    let key, payload: String
}

enum LoginPoll {
    case waiting, scanned, expired, confirmed([SessionCookie])
}

@MainActor
public final class LoginCode: ObservableObject {
    public enum Phase { case requesting, requestFailed, waiting, scanned, expired, saved, failed, cancelled }
    @Published public private(set) var phase = Phase.requesting
    @Published public private(set) var image: CGImage?
    private let accounts: SiteAccounts
    private let generate: () async throws -> LoginChallenge
    private let poll: (String) async throws -> LoginPoll
    private let pause: () async throws -> Void
    private let now: () -> Duration
    private var worker: Task<Void, Never>?
    private var operation: AccountOperation?

    public convenience init(accounts: SiteAccounts) {
        self.init(accounts: accounts, generate: LoginService.generate, poll: LoginService.poll)
    }

    init(accounts: SiteAccounts, generate: @escaping () async throws -> LoginChallenge,
         poll: @escaping (String) async throws -> LoginPoll,
         pause: @escaping () async throws -> Void = { try await Task.sleep(for: .seconds(2)) },
         now: (() -> Duration)? = nil) {
        self.accounts = accounts
        self.generate = generate
        self.poll = poll
        self.pause = pause
        let start = ContinuousClock.now
        self.now = now ?? { ContinuousClock.now - start }
    }

    public func cancel() {
        worker?.cancel()
        worker = nil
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
        do {
            let challenge = try await generate()
            try Task.checkCancellation()
            let deadline = now() + .seconds(180)
            guard let filter = CIFilter(name: "CIQRCodeGenerator", parameters: [
                "inputMessage": Data(challenge.payload.utf8), "inputCorrectionLevel": "M"
            ]), let code = filter.outputImage,
                  let qr = CIContext().createCGImage(code, from: code.extent) else { return .requestFailed }
            image = qr
            phase = .waiting
            while !Task.isCancelled {
                try await pause()
                try Task.checkCancellation()
                guard now() < deadline else { return .expired }
                let progress = try await poll(challenge.key)
                try Task.checkCancellation()
                guard now() < deadline else { return .expired }
                switch progress {
                case .waiting: phase = .waiting
                case .scanned: phase = .scanned
                case .expired: return .expired
                case .confirmed(let cookies):
                    image = nil
                    return await accounts.complete(op, cookies: cookies) == .saved ? .saved : .failed
                }
            }
        } catch {
            return phase == .requesting ? .requestFailed : .failed
        }
        return .failed
    }
}
