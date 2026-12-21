import CommonCrypto
import CryptoKit
import Foundation
import os

public enum CredentialProtection: Sendable {
    case unavailable, available
}

public enum VaultLockState: Sendable {
    case unavailable, empty, locked, unlocked, damaged
}

public enum VaultAccessError: Error, Equatable {
    case unavailable, invalidPassphrase, confirmationMismatch, wrongPassphraseOrDamaged, writeFailed, alreadyExists
}

public enum CredentialVaultError: Error, Equatable {
    case readFailed, writeFailed, clearFailed
}

protocol CredentialVault: Sendable {
    var protection: CredentialProtection { get }
    func readAll() throws -> [String: Data]
    func save(_ data: Data, site: String) throws
    func clear(site: String) throws
}

extension CredentialVault {
    func read(site: String) throws -> Data? { try readAll()[site] }
}

final class PassphraseVault: CredentialVault {
    // v1 authenticates magic + 16-byte random salt. AES.GCM generates a new nonce on every write.
    private static let magic = Data("LDAC01".utf8)
    private static let headerLength = magic.count + 16
    private typealias Records = [String: Data]
    private struct Session {
        let key: SymmetricKey
        var snapshot: Data
    }

    private let file: VaultFile
    private let session = OSAllocatedUnfairLock<Session?>(initialState: nil)

    init(directory: URL?) { file = VaultFile(directory: directory) }

    var hasSession: Bool { session.withLock { $0 != nil } }

    var protection: CredentialProtection { lockState == .unlocked ? .available : .unavailable }

    var lockState: VaultLockState {
        session.withLock { current in
            do {
                guard let bytes = try file.load() else { return current == nil ? .empty : .damaged }
                guard Self.validHeader(bytes) else { return .damaged }
                guard let current else { return .locked }
                return bytes == current.snapshot ? .unlocked : .damaged
            } catch { return .unavailable }
        }
    }

    func create(passphrase: String, confirmation: String) throws {
        guard passphrase.count >= 12, !passphrase.allSatisfy(\.isWhitespace) else {
            throw VaultAccessError.invalidPassphrase
        }
        guard passphrase == confirmation else { throw VaultAccessError.confirmationMismatch }
        try session.withLock { current in
            guard current == nil, try file.load() == nil else { throw VaultAccessError.alreadyExists }
            let salt = SymmetricKey(size: .bits128).withUnsafeBytes { Data($0) }
            let key = try Self.derive(passphrase, salt: salt)
            let sealed = try Self.seal([:], key: key, header: Self.magic + salt)
            try file.replace(sealed, expected: nil)
            current = Session(key: key, snapshot: sealed)
        }
    }

    func unlock(passphrase: String) throws {
        try session.withLock { current in
            guard current == nil else { throw VaultAccessError.alreadyExists }
            guard let bytes = try file.load(), Self.validHeader(bytes) else {
                throw VaultAccessError.wrongPassphraseOrDamaged
            }
            let salt = bytes[Self.magic.count..<Self.headerLength]
            let key = try Self.derive(passphrase, salt: salt)
            let candidate = Session(key: key, snapshot: bytes)
            _ = try Self.open(candidate)
            current = candidate
        }
    }

    func lock() { session.withLock { $0 = nil } }

    func reset() throws {
        try session.withLock {
            $0 = nil
            try file.remove()
        }
    }

    func readAll() throws -> [String: Data] {
        try session.withLock { try records($0) }
    }

    func save(_ data: Data, site: String) throws { try update(site, data) }
    func clear(site: String) throws { try update(site, nil) }

    private func records(_ current: Session?) throws -> Records {
        guard let current, try file.load() == current.snapshot else { throw VaultAccessError.unavailable }
        return try Self.open(current)
    }

    private func update(_ site: String, _ value: Data?) throws {
        try session.withLock { current in
            guard let active = current else { throw VaultAccessError.unavailable }
            var entries = try records(active)
            if value == nil && entries[site] == nil { return }
            entries[site] = value
            let bytes = try Self.seal(entries, key: active.key, header: active.snapshot.prefix(Self.headerLength))
            try file.replace(bytes, expected: active.snapshot)
            current?.snapshot = bytes
        }
    }

    private static func derive(_ passphrase: String, salt: Data) throws -> SymmetricKey {
        let normalized = passphrase.precomposedStringWithCanonicalMapping
        var bytes = [UInt8](repeating: 0, count: 32)
        defer { bytes.withUnsafeMutableBytes { _ = memset_s($0.baseAddress, $0.count, 0, $0.count) } }
        let result = normalized.withCString { password in
            CCKeyDerivationPBKDF(CCPBKDFAlgorithm(kCCPBKDF2), password, normalized.utf8.count,
                                 Array(salt), salt.count, CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256),
                                 600_000, &bytes, 32)
        }
        guard result == kCCSuccess else { throw VaultAccessError.unavailable }
        return SymmetricKey(data: bytes)
    }

    private static func validHeader(_ bytes: Data) -> Bool {
        bytes.count >= headerLength + 12 + 16 && bytes.starts(with: magic)
    }

    private static func seal(_ entries: Records, key: SymmetricKey, header: Data) throws -> Data {
        let plain = try JSONEncoder().encode(entries)
        guard let sealed = try AES.GCM.seal(plain, using: key, authenticating: header).combined else {
            throw VaultAccessError.writeFailed
        }
        return header + sealed
    }

    private static func open(_ session: Session) throws -> Records {
        do {
            let box = try AES.GCM.SealedBox(combined: session.snapshot.dropFirst(headerLength))
            let plain = try AES.GCM.open(box, using: session.key, authenticating: session.snapshot.prefix(headerLength))
            return try JSONDecoder().decode(Records.self, from: plain)
        } catch { throw VaultAccessError.wrongPassphraseOrDamaged }
    }
}
