// Built only by vault_probe.py with the production vault sources and synthetic inputs.
import Foundation

@main
struct VaultProbe {
    enum Failure: Error { case unexpected }

    static func main() {
        do {
            try run()
        } catch {
            exit(1)
        }
    }

    static func run() throws {
        let id = Bundle.main.bundleIdentifier ?? ""
        let prefix = "io.github.xuandyy.LinkDownloader.acceptance."
        guard id.hasPrefix(prefix), let token = UUID(uuidString: String(id.dropFirst(prefix.count))),
              CommandLine.arguments.count == 2, let phrase = readLine(), let sample = readLine() else {
            throw Failure.unexpected
        }
        let directory = URL.currentDirectory().appending(component: token.uuidString)
        let vault = PassphraseVault(directory: directory)
        let expected = Data(sample.utf8)
        let site = "fixture.invalid"
        let action = CommandLine.arguments[1]

        if action == "create" {
            guard vault.lockState == .empty else { throw Failure.unexpected }
            try vault.create(passphrase: phrase, confirmation: phrase)
            try vault.save(expected, site: site)
            return
        }
        guard vault.lockState == .locked else { throw Failure.unexpected }
        if action == "reject" {
            do {
                try vault.unlock(passphrase: phrase)
                throw Failure.unexpected
            } catch VaultAccessError.wrongPassphraseOrDamaged {
                guard vault.protection == .unavailable else { throw Failure.unexpected }
                return
            }
        }
        try vault.unlock(passphrase: phrase)
        if action == "erased" {
            guard try vault.read(site: site) == nil else { throw Failure.unexpected }
            try vault.reset()
            guard vault.lockState == .empty else { throw Failure.unexpected }
            return
        }
        guard try vault.read(site: site) == expected else { throw Failure.unexpected }
        switch action {
        case "read": break
        case "update": try vault.save(Data(expected.reversed()), site: site)
        case "clear": try vault.clear(site: site)
        case "contended":
            do {
                try vault.save(Data([0]), site: site)
                throw Failure.unexpected
            } catch VaultAccessError.writeFailed {
                guard try vault.read(site: site) == expected else { throw Failure.unexpected }
            }
        default: throw Failure.unexpected
        }
    }
}
