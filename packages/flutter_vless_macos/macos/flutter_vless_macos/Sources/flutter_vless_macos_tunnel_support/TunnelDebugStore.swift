import Foundation
import flutter_vless_macos_privacy

/// Stores provider diagnostics in memory and keeps an App Group fallback for
/// the containing app. Coalescing disk writes keeps bursts of logging from
/// rewriting the whole snapshot for every native callback.
final class TunnelDebugStore: @unchecked Sendable {
    static let shared = TunnelDebugStore()

    private let lock = NSLock()
    private let formatter = ISO8601DateFormatter()
    private let scheduleFlush: (@escaping @Sendable () -> Void) -> Void
    private var lines: [(text: String, bytes: Int)] = []
    private var storedBytes = 0
    private var options = try! VlessNativeOptions()
    private var readOptions: (() -> VlessNativeOptions?)?
    private var fileURL: URL?
    private var pendingFlush: UUID?
    private var needsInitialWrite = true
    private var fallbackMayExist = false

    init(scheduleFlush: @escaping (@escaping @Sendable () -> Void) -> Void = { work in
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 1, execute: work)
    }) {
        self.scheduleFlush = scheduleFlush
    }

    func configure(groupIdentifier: String?, options: VlessNativeOptions) {
        let group = groupIdentifier.flatMap { $0.isEmpty ? nil : $0 }
        let directory = group.flatMap {
            FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: $0)
        }
        configure(directory: directory, options: options,
                  readOptions: { group.flatMap { VlessSystemControl.options(group: $0) } })
    }

    func configure(directory: URL?, options: VlessNativeOptions, readOptions: (() -> VlessNativeOptions?)? = nil) {
        lock.lock(); defer { lock.unlock() }
        self.options = options
        self.readOptions = readOptions
        resetLines()
        pendingFlush = nil
        needsInitialWrite = true
        fileURL = directory?.appendingPathComponent(NativeLogPrivacy.providerLogFilename)
        fallbackMayExist = fileURL != nil
        if let directory { NativeLogPrivacy.removeLegacyProviderLog(in: directory) }
        if !currentOptions().diagnosticsEnabled { clearFallback() }
    }

    private func currentOptions() -> VlessNativeOptions {
        readOptions?() ?? options
    }

    func balancerDiagnosticsOptions() -> VlessNativeOptions? {
        lock.lock(); defer { lock.unlock() }
        let options = currentOptions()
        return options.diagnosticsEnabled && options.recordBalancerSelections ? options : nil
    }

    func append(_ message: NativeDiagnosticMessage, persistImmediately: Bool = false) {
        lock.lock()
        let options = currentOptions()
        guard options.diagnosticsEnabled else {
            clearFallback()
            lock.unlock()
            return
        }

        let text = "\(formatter.string(from: Date())) \(message.text)"
        let bytes = text.utf8.count + 1
        lines.append((text, bytes))
        storedBytes += bytes
        trim(to: options)
        guard fileURL != nil else {
            lock.unlock()
            return
        }
        if persistImmediately || needsInitialWrite {
            needsInitialWrite = false
            pendingFlush = nil
            writeFallback()
            lock.unlock()
            return
        }
        guard pendingFlush == nil else {
            lock.unlock()
            return
        }

        let token = UUID()
        pendingFlush = token
        lock.unlock()
        scheduleFlush { [weak self] in self?.flushPending(token) }
    }

    func snapshot() -> String {
        lock.lock(); defer { lock.unlock() }
        let options = currentOptions()
        guard options.diagnosticsEnabled else {
            clearFallback()
            return ""
        }
        trim(to: options)
        return joinedLines()
    }

    func logDirectoryURL() -> URL? {
        lock.lock(); defer { lock.unlock() }
        return fileURL?.deletingLastPathComponent()
    }

    /// Teardown drains the latest batch before the extension can be terminated.
    func flushPending(_ token: UUID? = nil) {
        lock.lock(); defer { lock.unlock() }
        guard let pending = pendingFlush, token == nil || pending == token else { return }
        pendingFlush = nil
        let options = currentOptions()
        guard options.diagnosticsEnabled else {
            clearFallback()
            return
        }
        trim(to: options)
        writeFallback()
    }

    private func joinedLines() -> String {
        lines.lazy.map(\.text).joined(separator: "\n")
    }

    private func resetLines() {
        lines.removeAll(keepingCapacity: true)
        storedBytes = 0
    }

    private func trim(to options: VlessNativeOptions) {
        var count = 0
        while count < lines.count,
              lines.count - count > options.diagnosticsMaxLines || storedBytes > options.diagnosticsMaxBytes {
            storedBytes -= lines[count].bytes
            count += 1
        }
        if count > 0 { lines.removeFirst(count) }
    }

    private func writeFallback() {
        guard let fileURL else { return }
        do {
            try joinedLines().write(to: fileURL, atomically: true, encoding: .utf8)
            fallbackMayExist = true
        } catch { }
    }

    private func clearFallback() {
        resetLines()
        pendingFlush = nil
        needsInitialWrite = true
        guard fallbackMayExist, let fileURL else { return }
        do {
            try FileManager.default.removeItem(at: fileURL)
            fallbackMayExist = false
        } catch let error as NSError where error.domain == NSCocoaErrorDomain && error.code == NSFileNoSuchFileError {
            fallbackMayExist = false
        } catch { }
    }
}
