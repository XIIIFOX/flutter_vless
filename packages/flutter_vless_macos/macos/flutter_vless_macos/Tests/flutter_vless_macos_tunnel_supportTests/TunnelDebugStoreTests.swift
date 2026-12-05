import Foundation
import XCTest
import flutter_vless_macos_privacy
@testable import flutter_vless_macos_tunnel_support

final class TunnelDebugStoreTests: XCTestCase {
    private final class Scheduler {
        private var work: [@Sendable () -> Void] = []
        func submit(_ job: @escaping @Sendable () -> Void) { work.append(job) }
        var pending: Int { work.count }
        func flush() {
            let jobs = work
            work.removeAll()
            jobs.forEach { $0() }
        }
    }

    private func fixture() throws -> (URL, URL, Scheduler, TunnelDebugStore) {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        addTeardownBlock { try FileManager.default.removeItem(at: directory) }
        let scheduler = Scheduler()
        let store = TunnelDebugStore(scheduleFlush: scheduler.submit)
        let log = directory.appendingPathComponent(NativeLogPrivacy.providerLogFilename)
        return (directory, log, scheduler, store)
    }

    func testBurstPublishesImmediateMemorySnapshotAndOneDiskBatch() throws {
        let (directory, log, scheduler, store) = try fixture()
        try store.configure(directory: directory, options: VlessNativeOptions())
        store.append("initial")
        let initialDisk = try String(contentsOf: log, encoding: .utf8)
        XCTAssertTrue(initialDisk.contains("initial"))
        for _ in 0..<97 { store.append("burst") }
        store.append("tail")

        XCTAssertEqual(store.snapshot().split(separator: "\n").count, 99)
        XCTAssertTrue(store.snapshot().contains("tail"))
        XCTAssertEqual(try String(contentsOf: log, encoding: .utf8), initialDisk)
        XCTAssertEqual(scheduler.pending, 1)
        scheduler.flush()
        XCTAssertEqual(try String(contentsOf: log, encoding: .utf8), store.snapshot())
        XCTAssertEqual(scheduler.pending, 0)
    }

    func testConfigurationChangeCannotFlushAnOlderSession() throws {
        let (directory, log, scheduler, store) = try fixture()
        let options = try VlessNativeOptions()
        store.configure(directory: directory, options: options)
        store.append("old-start")
        store.append("old-tail")
        store.configure(directory: directory, options: options)
        store.append("new-start")
        store.append("new-tail")
        scheduler.flush()
        let saved = try String(contentsOf: log, encoding: .utf8)
        XCTAssertFalse(saved.contains("old-"))
        XCTAssertTrue(saved.contains("new-start"))
        XCTAssertTrue(saved.contains("new-tail"))
    }

    func testLivePolicyShrinksSnapshotsAndRevokesPendingDiskWrite() throws {
        let (directory, log, scheduler, store) = try fixture()
        let initial = try VlessNativeOptions()
        var live = initial
        store.configure(directory: directory, options: initial, readOptions: { live })
        for _ in 0..<10 { store.append("bounded line") }
        live = try VlessNativeOptions(["diagnostics": ["maxBytes": 4096, "maxLines": 2]])
        XCTAssertEqual(store.snapshot().split(separator: "\n").count, 2)
        live = try VlessNativeOptions(["diagnostics": ["enabled": false]])
        scheduler.flush()
        XCTAssertEqual(store.snapshot(), "")
        XCTAssertFalse(FileManager.default.fileExists(atPath: log.path))
    }
    func testByteLimitAndImmediateTerminalReceipt() throws {
        let (directory, log, scheduler, store) = try fixture()
        try store.configure(directory: directory, options: VlessNativeOptions(["diagnostics": ["maxBytes": 4096]]))
        let multibyte = String(repeating: "☀️", count: 160)
        for _ in 0..<12 {
            store.append(NativeDiagnosticMessage(stringLiteral: multibyte))
        }
        let bounded = store.snapshot()
        XCTAssertLessThanOrEqual(bounded.utf8.count, 4096)
        XCTAssertLessThan(bounded.split(separator: "\n").count, 12)
        XCTAssertEqual(scheduler.pending, 1)
        store.append("finished", persistImmediately: true)
        let saved = try String(contentsOf: log, encoding: .utf8)
        XCTAssertTrue(saved.contains("finished"))
        scheduler.flush()
        XCTAssertEqual(try String(contentsOf: log, encoding: .utf8), saved)
        XCTAssertEqual(store.snapshot(), saved)
    }

    func testStopDrainsPendingTailAndBalancesOnlyUnderLiveOptIn() throws {
        let (directory, log, scheduler, store) = try fixture()
        let enabled = try VlessNativeOptions(["diagnostics": ["recordBalancerSelections": true]])
        var live = enabled
        store.configure(directory: directory, options: enabled, readOptions: { live })
        XCTAssertNotNil(store.balancerDiagnosticsOptions())
        store.append("stopping", persistImmediately: true)
        store.append("teardown completed")
        store.flushPending()
        let saved = try String(contentsOf: log, encoding: .utf8)
        XCTAssertEqual(saved, store.snapshot())
        XCTAssertTrue(saved.contains("teardown completed"))
        scheduler.flush()
        XCTAssertEqual(try String(contentsOf: log, encoding: .utf8), saved)
        live = try VlessNativeOptions()
        XCTAssertNil(store.balancerDiagnosticsOptions())
        live = try VlessNativeOptions(["diagnostics": ["enabled": false, "recordBalancerSelections": true]])
        XCTAssertNil(store.balancerDiagnosticsOptions())
    }
}
