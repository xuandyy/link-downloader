import Foundation
import MediaClient

/// Serialize rotations and logout independently of the task pipe. A callback
/// queued before logout must never reinstall a now revoked revision.
final class SessionGrants: @unchecked Sendable {
    private let queue = DispatchQueue(label: "LiveSession.grants")
    private var channel: PrivateChannel?
    private var active = [String: UUID]()
    private var revoked = Set<UUID>()
    @MainActor var onRevoke: ((UUID) -> Void)?

    func current(_ site: AccountSite, _ version: UUID) -> Bool {
        queue.sync { active[site.rawValue] == version && !revoked.contains(version) }
    }

    func attach(_ new: PrivateChannel?) {
        queue.async {
            self.channel = new
            self.active.removeAll()
        }
    }

    func revoke(_ site: String, _ version: UUID) {
        queue.sync {
            revoked.insert(version)
            Task { @MainActor in self.onRevoke?(version) }
            guard active[site] == version else { return }
            active[site] = nil
            if let data = try? JSONEncoder().encode(["revoke": site]), channel?.send(data) == true { return }
            channel?.close()
            active.removeAll()
        }
    }

    private static func frame(_ site: String, _ grant: AccountAuthorization) -> Data? {
        struct Envelope: Encodable {
            let site: String
            let revision, identity: UUID
            let cookies: [SessionCookie]
        }
        let frame = Envelope(site: site, revision: grant.version, identity: grant.accountID, cookies: grant.cookies)
        guard let data = try? JSONEncoder().encode(frame), data.count < 262144 else { return nil }
        return data
    }

    static func fits(_ site: AccountSite, _ cookies: [SessionCookie]) -> Bool {
        // Both UUIDs have fixed encoded lengths. Include JSON escaping and all frame fields.
        frame(site.rawValue, AccountAuthorization(accountID: UUID(), version: UUID(), cookies: cookies)) != nil
    }

    func install(_ site: String, _ grant: AccountAuthorization) async -> Bool {
        return await withCheckedContinuation { continuation in
            queue.async {
                guard !self.revoked.contains(grant.version), let channel = self.channel else {
                    continuation.resume(returning: false)
                    return
                }
                if self.active[site] == grant.version {
                    continuation.resume(returning: true)
                    return
                }
                guard let data = Self.frame(site, grant), channel.send(data) else {
                    continuation.resume(returning: false)
                    return
                }
                self.active[site] = grant.version
                continuation.resume(returning: true)
            }
        }
    }
}
