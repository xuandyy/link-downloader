import Foundation
import MediaClient

/// Serialize rotations and logout independently of the task pipe. A callback
/// queued before logout must never reinstall a now revoked revision.
final class SessionGrants: @unchecked Sendable {
    private let queue = DispatchQueue(label: "LiveSession.grants")
    private var channel: PrivateChannel?
    private var active = [String: UUID]()
    private var revoked = Set<UUID>()

    func attach(_ new: PrivateChannel?) {
        queue.async {
            self.channel = new
            self.active.removeAll()
        }
    }

    func revoke(_ site: String, _ version: UUID) {
        queue.sync {
            revoked.insert(version)
            guard active[site] == version else { return }
            active[site] = nil
            if let data = try? JSONEncoder().encode(["revoke": site]), channel?.send(data) == true { return }
            channel?.close()
            active.removeAll()
        }
    }

    func install(_ site: String, _ grant: AccountAuthorization) async -> Bool {
        struct Envelope: Encodable {
            let site: String
            let revision, identity: UUID
            let cookies: [SessionCookie]
        }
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
                let frame = Envelope(site: site, revision: grant.version, identity: grant.accountID, cookies: grant.cookies)
                guard let data = try? JSONEncoder().encode(frame), channel.send(data) else {
                    continuation.resume(returning: false)
                    return
                }
                self.active[site] = grant.version
                continuation.resume(returning: true)
            }
        }
    }
}
