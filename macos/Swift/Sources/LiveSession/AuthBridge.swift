import CoreGraphics
import Darwin
import Foundation
import os

public enum BilibiliLoginMode: String, Codable, Sendable, CaseIterable {
    case tv, web
}

public enum LoginSource: String, Codable, Sendable, Equatable {
    case biliTv, biliWeb, chrome, imported
}

struct BilibiliLoginMeta: Codable, Equatable, Sendable {
    var loginType: String?
    var refreshToken: String?
    var tvRefreshToken: String?
    var tvExpiresAt: Double?

    init(
        loginType: String? = nil,
        refreshToken: String? = nil,
        tvRefreshToken: String? = nil,
        tvExpiresAt: Double? = nil
    ) {
        self.loginType = loginType
        self.refreshToken = refreshToken
        self.tvRefreshToken = tvRefreshToken
        self.tvExpiresAt = tvExpiresAt
    }
}

enum BilibiliRefreshState: String, Codable, Sendable {
    case valid, expired, offline
}

struct BilibiliRefreshResult: Sendable {
    let state: BilibiliRefreshState
    let refreshed: Bool
    let refreshStatus: String
    let identity: String?
    let name: String?
    let vip: Bool
    let vipLabel: String?
    let cookies: [SessionCookie]
    let meta: BilibiliLoginMeta?
}

struct BrowserInfo: Sendable {
    let available: Bool
    let browsers: [String]
    let selected: String?
    let used: Bool
    let profileDir: String?

    init(available: Bool, browsers: [String], selected: String?, used: Bool, profileDir: String? = nil) {
        self.available = available
        self.browsers = browsers
        self.selected = selected
        self.used = used
        self.profileDir = profileDir
    }
}

struct BrowserOpenResult: Sendable {
    let ok: Bool
    let browser: String?
    let pid: Int32?
    let error: String?
    let message: String?

    init(ok: Bool, browser: String? = nil, pid: Int32? = nil, error: String? = nil, message: String? = nil) {
        self.ok = ok
        self.browser = browser
        self.pid = pid
        self.error = error
        self.message = message
    }
}

struct BrowserReadResult: Sendable {
    let ok: Bool
    let browser: String?
    let sites: [AccountSite: [SessionCookie]]
    let hasLogin: [AccountSite: Bool]
    let error: String?
    let message: String?

    init(
        ok: Bool,
        browser: String? = nil,
        sites: [AccountSite: [SessionCookie]] = [:],
        hasLogin: [AccountSite: Bool] = [:],
        error: String? = nil,
        message: String? = nil
    ) {
        self.ok = ok
        self.browser = browser
        self.sites = sites
        self.hasLogin = hasLogin
        self.error = error
        self.message = message
    }
}

enum AuthBridgeError: Error {
    case launchFailed
    case timedOut
    case cancelled
    case invalidResponse
    case commandFailed
}

protocol BilibiliQRSession: Sendable {
    func generate(existingCookies: [SessionCookie]) async throws -> LoginChallenge
    func poll() async throws -> LoginPoll
    func cancel() async
}

protocol AuthTransport: Sendable {
    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession
    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult
    func logoutBilibili(cookies: [SessionCookie]) async
    func browserInfo(profileRoot: URL) async -> BrowserInfo
    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult
    func browserStatus(profileRoot: URL, browser: String?) async throws -> (running: Bool, pids: [Int32])
    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool
    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult
    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool
    func clearBrowserProfiles(profileRoot: URL) async -> Bool
    func hasVisibleWindow(pids: [Int32]) throws -> Bool
}

final class PythonAuthTransport: AuthTransport, @unchecked Sendable {
    let root: URL
    private let pythonURL: URL
    private let scriptURL: URL
    private let queue = DispatchQueue(label: "LiveSession.auth.bridge", attributes: .concurrent)

    init(root: URL) {
        self.root = root
        self.pythonURL = root.appendingPathComponent(".venv-macos/bin/python")
        self.scriptURL = root.appendingPathComponent("macos/engine/mac_auth.py")
    }

    func startBilibiliQR(mode: BilibiliLoginMode) -> any BilibiliQRSession {
        PythonBilibiliQRSession(root: root, pythonURL: pythonURL, scriptURL: scriptURL, mode: mode)
    }

    func refreshBilibili(cookies: [SessionCookie], meta: BilibiliLoginMeta?, force: Bool) async -> BilibiliRefreshResult {
        struct Request: Encodable {
            let cookies: [SessionCookie]
            let meta: BilibiliLoginMeta?
            let force: Bool
        }
        struct Response: Decodable {
            let state: String
            let refreshed: Bool?
            let refreshStatus: String?
            let identity: String?
            let name: String?
            let vip: Bool?
            let vipLabel: String?
            let cookies: [SessionCookie]?
            let meta: BilibiliLoginMeta?
        }
        let fallback = BilibiliRefreshResult(
            state: .offline, refreshed: false, refreshStatus: "failed",
            identity: nil, name: nil, vip: false, vipLabel: nil,
            cookies: cookies, meta: meta
        )
        guard let body = try? JSONEncoder().encode(Request(cookies: cookies, meta: meta, force: force)),
              let data = await runOneShot(args: ["bili-refresh"], stdinData: body, timeout: 25),
              let reply = try? JSONDecoder().decode(Response.self, from: data),
              let state = BilibiliRefreshState(rawValue: reply.state) else {
            return fallback
        }
        return BilibiliRefreshResult(
            state: state,
            refreshed: reply.refreshed ?? false,
            refreshStatus: reply.refreshStatus ?? "failed",
            identity: reply.identity,
            name: reply.name,
            vip: reply.vip ?? false,
            vipLabel: reply.vipLabel,
            cookies: reply.cookies ?? cookies,
            meta: reply.meta ?? meta
        )
    }

    func logoutBilibili(cookies: [SessionCookie]) async {
        struct Request: Encodable { let cookies: [SessionCookie] }
        guard let body = try? JSONEncoder().encode(Request(cookies: cookies)) else { return }
        _ = await runOneShot(args: ["bili-logout"], stdinData: body, timeout: 10)
    }

    func browserInfo(profileRoot: URL) async -> BrowserInfo {
        struct Response: Decodable {
            let available: Bool
            let browsers: [String]?
            let selected: String?
            let used: Bool?
            let profileDir: String?
        }
        guard let data = await runOneShot(args: ["browser-info", "--profile-root", profileRoot.path], timeout: 10),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return BrowserInfo(available: false, browsers: [], selected: nil, used: false)
        }
        return BrowserInfo(
            available: reply.available,
            browsers: reply.browsers ?? [],
            selected: reply.selected,
            used: reply.used ?? false,
            profileDir: reply.profileDir
        )
    }

    func openBrowser(profileRoot: URL, site: AccountSite) async -> BrowserOpenResult {
        struct Response: Decodable {
            let ok: Bool
            let browser: String?
            let pid: Int32?
            let error: String?
            let message: String?
        }
        let args = ["browser-open", "--profile-root", profileRoot.path, "--site", site.rawValue]
        guard let data = await runOneShot(args: args, timeout: 20),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return BrowserOpenResult(ok: false, error: "launch_failed", message: "未能启动独立浏览器，请重试。")
        }
        return BrowserOpenResult(
            ok: reply.ok, browser: reply.browser, pid: reply.pid, error: reply.error, message: reply.message
        )
    }

    private func appendBrowser(_ browser: String?, to args: inout [String]) {
        if let browser {
            let trimmed = browser.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                args.append(contentsOf: ["--browser", trimmed])
            }
        }
    }

    func browserStatus(profileRoot: URL, browser: String?) async throws -> (running: Bool, pids: [Int32]) {
        struct Response: Decodable {
            let running: Bool
            let pids: [Int32]
        }
        var args = ["browser-status", "--profile-root", profileRoot.path]
        appendBrowser(browser, to: &args)
        guard let data = await runOneShot(args: args, timeout: 8) else { throw AuthBridgeError.commandFailed }
        guard let reply = try? JSONDecoder().decode(Response.self, from: data),
              reply.running == !reply.pids.isEmpty, reply.pids.allSatisfy({ $0 > 1 }) else {
            throw AuthBridgeError.invalidResponse
        }
        return (reply.running, reply.pids)
    }

    func closeBrowser(profileRoot: URL, browser: String?) async -> Bool {
        struct Response: Decodable {
            let ok: Bool
            let stopped: Bool?
        }
        var args = ["browser-close", "--profile-root", profileRoot.path]
        appendBrowser(browser, to: &args)
        guard let data = await runOneShot(args: args, timeout: 15),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return false
        }
        return reply.ok && (reply.stopped ?? true)
    }

    func readBrowserCookies(profileRoot: URL, sites: [AccountSite], browser: String?) async -> BrowserReadResult {
        struct Response: Decodable {
            let ok: Bool
            let browser: String?
            let sites: [String: [SessionCookie]]?
            let hasLogin: [String: Bool]?
            let error: String?
            let message: String?
        }
        let csv = sites.map(\.rawValue).joined(separator: ",")
        var args = ["browser-read", "--profile-root", profileRoot.path, "--sites", csv]
        appendBrowser(browser, to: &args)
        guard let data = await runOneShot(args: args, timeout: 30),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return BrowserReadResult(ok: false, error: "read_failed", message: "未能读取浏览器登录信息。")
        }
        var mappedSites: [AccountSite: [SessionCookie]] = [:]
        for (key, value) in reply.sites ?? [:] {
            if let site = AccountSite(rawValue: key) { mappedSites[site] = value }
        }
        var mappedHasLogin: [AccountSite: Bool] = [:]
        for (key, value) in reply.hasLogin ?? [:] {
            if let site = AccountSite(rawValue: key) { mappedHasLogin[site] = value }
        }
        return BrowserReadResult(
            ok: reply.ok,
            browser: reply.browser,
            sites: mappedSites,
            hasLogin: mappedHasLogin,
            error: reply.error,
            message: reply.message
        )
    }

    func logoutBrowserSite(profileRoot: URL, site: AccountSite, browser: String?) async -> Bool {
        struct Response: Decodable {
            let ok: Bool
        }
        var args = ["browser-logout", "--profile-root", profileRoot.path, "--site", site.rawValue]
        appendBrowser(browser, to: &args)
        guard let data = await runOneShot(args: args, timeout: 25),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return false
        }
        return reply.ok
    }

    func clearBrowserProfiles(profileRoot: URL) async -> Bool {
        struct Response: Decodable {
            let ok: Bool
        }
        let args = ["browser-clear", "--profile-root", profileRoot.path]
        guard let data = await runOneShot(args: args, timeout: 15),
              let reply = try? JSONDecoder().decode(Response.self, from: data) else {
            return false
        }
        return reply.ok
    }

    func hasVisibleWindow(pids: [Int32]) throws -> Bool {
        guard !pids.isEmpty else { throw AuthBridgeError.invalidResponse }
        let targets = Set(pids)
        // Include minimized and other-Space windows (omit .optionOnScreenOnly) so
        // minimizing or switching Spaces never triggers premature auto-close.
        guard let list = CGWindowListCopyWindowInfo(
            [.excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]], !list.isEmpty else {
            throw AuthBridgeError.commandFailed
        }
        for info in list {
            guard let owner = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value,
                  targets.contains(owner) else { continue }
            let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? -1
            guard layer == 0 else { continue }
            guard let bounds = info[kCGWindowBounds as String] as? [String: Any],
                  let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                  rect.width >= 100 && rect.height >= 100 else { continue }
            return true
        }
        return false
    }

    private func runOneShot(args: [String], stdinData: Data? = nil, timeout: TimeInterval) async -> Data? {
        let activePID = OSAllocatedUnfairLock<pid_t?>(initialState: nil)
        let cancelled = OSAllocatedUnfairLock<Bool>(initialState: false)
        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                queue.async { [root, pythonURL, scriptURL] in
                    if cancelled.withLock({ $0 }) {
                        continuation.resume(returning: nil)
                        return
                    }
                    let process = Process()
                    let stdinPipe = Pipe()
                    let stdoutPipe = Pipe()
                    process.executableURL = pythonURL
                    process.arguments = ["-I", "-B", scriptURL.path] + args
                    process.currentDirectoryURL = root
                    process.standardInput = stdinPipe
                    process.standardOutput = stdoutPipe
                    process.standardError = FileHandle.nullDevice
                    do {
                        try process.run()
                    } catch {
                        try? stdinPipe.fileHandleForWriting.close()
                        try? stdoutPipe.fileHandleForReading.close()
                        continuation.resume(returning: nil)
                        return
                    }
                    activePID.withLock { $0 = process.processIdentifier }
                    if cancelled.withLock({ $0 }) {
                        activePID.withLock { $0 = nil }
                        Self.terminateProcess(process)
                        try? stdinPipe.fileHandleForWriting.close()
                        try? stdoutPipe.fileHandleForReading.close()
                        continuation.resume(returning: nil)
                        return
                    }
                    let writer = stdinPipe.fileHandleForWriting
                    _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
                    if let stdinData {
                        var payload = stdinData
                        payload.append(10)
                        try? writer.write(contentsOf: payload)
                    }
                    try? writer.close()

                    let output = Self.readToEnd(
                        handle: stdoutPipe.fileHandleForReading,
                        maxBytes: 2_097_152,
                        deadline: ContinuousClock.now + .milliseconds(Int(timeout * 1000)),
                        isCancelled: { cancelled.withLock { $0 } }
                    )
                    try? stdoutPipe.fileHandleForReading.close()

                    if output == nil || cancelled.withLock({ $0 }) {
                        activePID.withLock { $0 = nil }
                        Self.terminateProcess(process)
                        continuation.resume(returning: nil)
                        return
                    }
                    let exitDeadline = ContinuousClock.now + .seconds(2)
                    while process.isRunning && ContinuousClock.now < exitDeadline {
                        usleep(10_000)
                    }
                    activePID.withLock { $0 = nil }
                    if process.isRunning {
                        Self.terminateProcess(process)
                    }
                    guard process.terminationStatus == 0, let output, !output.isEmpty else {
                        continuation.resume(returning: nil)
                        return
                    }
                    continuation.resume(returning: output)
                }
            }
        } onCancel: {
            cancelled.withLock { $0 = true }
            if let pid = activePID.withLock({ $0 }), pid > 1 {
                Self.signalProcessOrGroup(pid, signal: SIGTERM)
            }
        }
    }

    fileprivate static func signalProcessOrGroup(_ pid: pid_t, signal: Int32) {
        guard pid > 1 else { return }
        if getpgid(pid) == pid {
            if kill(-pid, signal) == 0 { return }
        }
        _ = kill(pid, signal)
    }

    fileprivate static func terminateProcess(_ process: Process) {
        guard process.isRunning else { return }
        let pid = process.processIdentifier
        signalProcessOrGroup(pid, signal: SIGTERM)
        let deadline = ContinuousClock.now + .milliseconds(500)
        while process.isRunning && ContinuousClock.now < deadline {
            usleep(10_000)
        }
        if process.isRunning && pid > 1 {
            signalProcessOrGroup(pid, signal: SIGKILL)
        }
        process.waitUntilExit()
    }

    private static func readToEnd(
        handle: FileHandle,
        maxBytes: Int,
        deadline: ContinuousClock.Instant,
        isCancelled: () -> Bool
    ) -> Data? {
        let fd = handle.fileDescriptor
        var collected = Data()
        var buffer = [UInt8](repeating: 0, count: 16384)
        while true {
            if isCancelled() || ContinuousClock.now >= deadline { return nil }
            let remaining = deadline - ContinuousClock.now
            let millis = max(1, min(100, Int32(remaining.components.seconds * 1000 + remaining.components.attoseconds / 1_000_000_000_000_000)))
            var pfd = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let ready = Darwin.poll(&pfd, 1, millis)
            if ready < 0 {
                if errno == EINTR { continue }
                return nil
            }
            if ready == 0 { continue }
            let count = Darwin.read(fd, &buffer, buffer.count)
            if count < 0 {
                if errno == EINTR { continue }
                return nil
            }
            if count == 0 { return collected }
            guard collected.count + count <= maxBytes else { return nil }
            collected.append(contentsOf: buffer.prefix(count))
        }
    }
}

private final class PythonBilibiliQRSession: BilibiliQRSession, @unchecked Sendable {
    private let root: URL
    private let pythonURL: URL
    private let scriptURL: URL
    private let mode: BilibiliLoginMode
    private let queue = DispatchQueue(label: "LiveSession.auth.biliqr")
    private let cancelled = OSAllocatedUnfairLock<Bool>(initialState: false)
    private let activePID = OSAllocatedUnfairLock<pid_t?>(initialState: nil)
    private var process: Process?
    private var stdinPipe: Pipe?
    private var stdoutPipe: Pipe?
    private var readBuffer = Data()

    init(root: URL, pythonURL: URL, scriptURL: URL, mode: BilibiliLoginMode) {
        self.root = root
        self.pythonURL = pythonURL
        self.scriptURL = scriptURL
        self.mode = mode
    }

    deinit {
        cancelled.withLock { $0 = true }
        activePID.withLock { $0 = nil }
        if let process {
            PythonAuthTransport.terminateProcess(process)
        }
    }

    func generate(existingCookies: [SessionCookie]) async throws -> LoginChallenge {
        struct Request: Encodable {
            let cmd = "generate"
            let cookies: [SessionCookie]
        }
        struct Response: Decodable {
            let ok: Bool
            let key: String?
            let payload: String?
            let mode: String?
            let error: String?
            let message: String?
        }
        let body = try JSONEncoder().encode(Request(cookies: existingCookies))
        let line = try await exchange(requestLine: body, launch: true, timeout: 20)
        guard let reply = try? JSONDecoder().decode(Response.self, from: line),
              reply.ok, let key = reply.key, let payload = reply.payload else {
            throw AuthBridgeError.commandFailed
        }
        return LoginChallenge(key: key, payload: payload)
    }

    func poll() async throws -> LoginPoll {
        struct Request: Encodable { let cmd = "poll" }
        struct Response: Decodable {
            let ok: Bool
            let status: String?
            let message: String?
            let cookies: [SessionCookie]?
            let meta: BilibiliLoginMeta?
        }
        let body = try JSONEncoder().encode(Request())
        let line = try await exchange(requestLine: body, launch: false, timeout: 20)
        guard let reply = try? JSONDecoder().decode(Response.self, from: line),
              reply.ok, let status = reply.status else {
            throw AuthBridgeError.commandFailed
        }
        switch status {
        case "waiting": return .waiting
        case "scanned": return .scanned
        case "expired": return .expired
        case "confirmed": return .confirmed(reply.cookies ?? [], reply.meta)
        default: throw AuthBridgeError.commandFailed
        }
    }

    func cancel() async {
        cancelled.withLock { $0 = true }
        if let pid = activePID.withLock({ $0 }), pid > 1 {
            PythonAuthTransport.signalProcessOrGroup(pid, signal: SIGTERM)
        }
        await withCheckedContinuation { continuation in
            queue.async {
                self.stopLocked()
                continuation.resume()
            }
        }
    }

    private func exchange(requestLine: Data, launch: Bool, timeout: TimeInterval) async throws -> Data {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                queue.async {
                    if self.cancelled.withLock({ $0 }) {
                        continuation.resume(throwing: AuthBridgeError.cancelled)
                        return
                    }
                    if launch {
                        self.stopLocked()
                        let process = Process()
                        let stdin = Pipe()
                        let stdout = Pipe()
                        process.executableURL = self.pythonURL
                        process.arguments = ["-I", "-B", self.scriptURL.path, "bili-qr", "--mode", self.mode.rawValue]
                        process.currentDirectoryURL = self.root
                        process.standardInput = stdin
                        process.standardOutput = stdout
                        process.standardError = FileHandle.nullDevice
                        do {
                            try process.run()
                        } catch {
                            try? stdin.fileHandleForWriting.close()
                            try? stdout.fileHandleForReading.close()
                            continuation.resume(throwing: AuthBridgeError.launchFailed)
                            return
                        }
                        _ = fcntl(stdin.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
                        self.process = process
                        self.stdinPipe = stdin
                        self.stdoutPipe = stdout
                        self.readBuffer.removeAll()
                        self.activePID.withLock { $0 = process.processIdentifier }
                        if self.cancelled.withLock({ $0 }) {
                            self.stopLocked()
                            continuation.resume(throwing: AuthBridgeError.cancelled)
                            return
                        }
                    }
                    guard let stdin = self.stdinPipe, let stdout = self.stdoutPipe else {
                        continuation.resume(throwing: AuthBridgeError.launchFailed)
                        return
                    }
                    var payload = requestLine
                    payload.append(10)
                    do {
                        try stdin.fileHandleForWriting.write(contentsOf: payload)
                    } catch {
                        self.stopLocked()
                        continuation.resume(throwing: AuthBridgeError.commandFailed)
                        return
                    }
                    guard let line = self.readLineLocked(
                        handle: stdout.fileHandleForReading,
                        deadline: ContinuousClock.now + .milliseconds(Int(timeout * 1000))
                    ) else {
                        self.stopLocked()
                        let error: AuthBridgeError = self.cancelled.withLock({ $0 }) ? .cancelled : .timedOut
                        continuation.resume(throwing: error)
                        return
                    }
                    continuation.resume(returning: line)
                }
            }
        } onCancel: {
            self.cancelled.withLock { $0 = true }
            if let pid = self.activePID.withLock({ $0 }), pid > 1 {
                PythonAuthTransport.signalProcessOrGroup(pid, signal: SIGTERM)
            }
        }
    }

    private func readLineLocked(handle: FileHandle, deadline: ContinuousClock.Instant) -> Data? {
        let fd = handle.fileDescriptor
        var chunk = [UInt8](repeating: 0, count: 4096)
        while true {
            if let newline = readBuffer.firstIndex(of: 10) {
                let line = Data(readBuffer[..<newline])
                readBuffer.removeSubrange(...newline)
                return line
            }
            if cancelled.withLock({ $0 }) || ContinuousClock.now >= deadline { return nil }
            let remaining = deadline - ContinuousClock.now
            let millis = max(1, min(100, Int32(remaining.components.seconds * 1000 + remaining.components.attoseconds / 1_000_000_000_000_000)))
            var pfd = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let ready = Darwin.poll(&pfd, 1, millis)
            if ready < 0 {
                if errno == EINTR { continue }
                return nil
            }
            if ready == 0 { continue }
            let count = Darwin.read(fd, &chunk, chunk.count)
            if count <= 0 {
                if count < 0 && errno == EINTR { continue }
                return nil
            }
            guard readBuffer.count + count <= 1_048_576 else { return nil }
            readBuffer.append(contentsOf: chunk.prefix(count))
        }
    }

    private func stopLocked() {
        if let stdin = stdinPipe {
            try? stdin.fileHandleForWriting.write(contentsOf: Data("{\"cmd\":\"cancel\"}\n".utf8))
            try? stdin.fileHandleForWriting.close()
        }
        stdinPipe = nil
        if let stdout = stdoutPipe {
            try? stdout.fileHandleForReading.close()
        }
        stdoutPipe = nil
        readBuffer.removeAll()
        activePID.withLock { $0 = nil }
        if let process {
            self.process = nil
            PythonAuthTransport.terminateProcess(process)
        }
    }
}
