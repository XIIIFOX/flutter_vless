import Foundation
import XCTest
@testable import flutter_vless_macos_tunnel_support

/// Every query is injected. These cases exercise collection scheduling and
/// ownership without starting DNS, a VPN, Core, or a recurring background timer.
final class TunnelEndpointCollectionScheduleTests: XCTestCase {
    private let path = TunnelEndpointPath(generation: 1, interfaceIndex: 4, interfaceName: "en0",
        supportsIPv4: true, supportsIPv6: true, supportsDNS: true)
    private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    private final class Capture: @unchecked Sendable {
        private let lock = NSLock()
        private var closes = 0
        private var messages: [String] = []
        private var callback: ((TunnelEndpointDNSAnswer) -> Void)?
        private var queue: DispatchQueue?
        private var current = true

        func didClose() {
            lock.lock(); defer { lock.unlock() }
            closes += 1
        }

        func record(_ message: NativeDiagnosticMessage) {
            lock.lock(); defer { lock.unlock() }
            messages.append(message.text)
        }

        func didRegister(_ callback: @escaping (TunnelEndpointDNSAnswer) -> Void, queue: DispatchQueue) {
            lock.lock(); defer { lock.unlock() }
            self.callback = callback
            self.queue = queue
        }

        func revoke() {
            lock.lock(); defer { lock.unlock() }
            current = false
        }

        func isCurrent() -> Bool {
            lock.lock(); defer { lock.unlock() }
            return current
        }

        var snapshot: (closes: Int, messages: [String], callback: ((TunnelEndpointDNSAnswer) -> Void)?, queue: DispatchQueue?) {
            lock.lock(); defer { lock.unlock() }
            return (closes, messages, callback, queue)
        }
    }

    func testFullTwoSecondWindowRetainsAAAAArrivingAt1900Milliseconds() async throws {
        let capture = Capture()
        let clock = EndpointDeadlineTestScheduler()
        let registered = expectation(description: "deadline registered")
        clock.scheduled = { registered.fulfill() }
        let ready = expectation(description: "collection completed")
        var receiveAnswer: ((TunnelEndpointDNSAnswer) -> Void)?
        let task = Task {
            let answers = try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: 4, now: clock.now, event: capture.record, schedule: clock.schedule,
                query: { host, _, _, receive in
                    receiveAnswer = receive
                    receive(.init(hostname: host, text: "192.0.2.197", interfaceIndex: 0, ttl: 30, added: true))
                    return { capture.didClose() }
                })
            ready.fulfill()
            return answers
        }
        await fulfillment(of: [registered], timeout: 1)
        XCTAssertEqual(clock.snapshot.deadlines, [2])
        clock.advance(to: 1.9)
        try XCTUnwrap(receiveAnswer)(.init(hostname: "schedule.fixture.invalid", text: "2001:db8::197", interfaceIndex: 0, ttl: 30, added: true))
        await clock.drain()
        XCTAssertEqual(capture.snapshot.closes, 0, "A callback before the deadline must remain part of the same query")
        clock.advance(to: 2)
        await fulfillment(of: [ready], timeout: 1)
        let answers = try await task.value
        XCTAssertEqual(answers.map(\.address.family), [.ipv4, .ipv6])
        XCTAssertEqual(capture.snapshot.closes, 1)
        XCTAssertEqual(clock.snapshot.cancellations, 1)
        XCTAssertEqual(capture.snapshot.messages.count, 2)
    }

    func testShortRemainingDeadlineIsNotRenewedAndDoesNotFireEarly() async throws {
        let capture = Capture(), clock = EndpointDeadlineTestScheduler()
        let registered = expectation(description: "short collection timer registered")
        clock.scheduled = { registered.fulfill() }
        let task = Task {
            try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: 0.25, now: clock.now, event: capture.record, schedule: clock.schedule,
                query: { _, _, queue, receive in
                    clock.advance(to: 0.05) // Registration consumes the caller's budget.
                    capture.didRegister(receive, queue: queue)
                    return { capture.didClose() }
                })
        }
        defer { task.cancel() }
        await fulfillment(of: [registered], timeout: 2)
        XCTAssertEqual(clock.snapshot.deadlines, [0.25])
        clock.advance(to: 0.1)
        try XCTUnwrap(capture.snapshot.callback)(.init(hostname: "schedule.fixture.invalid",
            text: "192.0.2.197", interfaceIndex: 0, ttl: 30, added: true))
        clock.advance(to: 0.249)
        await clock.drain()
        XCTAssertEqual(capture.snapshot.closes, 0)
        clock.advance(to: 0.25)
        await clock.drain()
        guard capture.snapshot.closes == 1 else { return XCTFail("Did not close at the caller's deadline") }
        let answers = try await task.value
        XCTAssertEqual(answers.count, 1)
        XCTAssertEqual(answers.first?.receivedAt, 0.1)
        XCTAssertEqual(clock.snapshot.cancellations, 1)
    }

    func testOnQueueAnswerSurvivesPendingDeadlineWithoutExtendingTTL() async throws {
        let capture = Capture(), clock = EndpointDeadlineTestScheduler()
        let answers = try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
            deadline: 4, now: clock.now, event: capture.record, schedule: clock.fireOnNextTurn,
            query: { host, _, queue, receive in
                queue.async {
                    clock.advance(to: 0.1)
                    receive(.init(hostname: host, text: "192.0.2.1", interfaceIndex: 0, ttl: 1, added: true))
                    clock.advance(to: 1.9)
                    receive(.init(hostname: host, text: "192.0.2.2", interfaceIndex: 0, ttl: 30, added: true))
                    clock.advance(to: 2)
                    receive(.init(hostname: host, text: "192.0.2.3", interfaceIndex: 0, ttl: 30, added: true))
                    XCTAssertEqual(capture.snapshot.closes, 0)
                }
                return { capture.didClose() }
            })
        XCTAssertEqual(answers.map { $0.address.text }, ["192.0.2.2"])
        XCTAssertEqual(answers.first?.receivedAt, 1.9)
        XCTAssertEqual(capture.snapshot.closes, 1)
    }

    func testExpiredRegistrationClosesOnceWithoutArmingAnotherTimer() async throws {
        let capture = Capture(), clock = EndpointDeadlineTestScheduler()
        do {
            _ = try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: 0.25, now: clock.now, event: capture.record, schedule: { queue, delay, action in
                    XCTFail("Registration already consumed the deadline")
                    return clock.fireOnNextTurn(queue, delay, action)
                }, query: { _, _, _, _ in
                    clock.advance(to: 0.4)
                    return { capture.didClose() }
                })
            XCTFail("Accepted an expired registration")
        } catch { XCTAssertEqual(error as? TunnelEndpointResolver.CandidateFailure, .deadlineExceeded) }
        XCTAssertEqual(capture.snapshot.closes, 1)
    }

    func testCancellationClosesOnceAndLateCallbackCannotRestartTimer() async throws {
        let capture = Capture()
        let entered = expectation(description: "inert query registered")
        let task = Task {
            try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: now + 4, event: capture.record, query: { _, _, queue, receive in
                    capture.didRegister(receive, queue: queue)
                    entered.fulfill()
                    return { capture.didClose() }
                })
        }
        await fulfillment(of: [entered], timeout: 1)
        task.cancel()
        do { _ = try await task.value; XCTFail("Cancelled collection succeeded") }
        catch { XCTAssertTrue(error is CancellationError) }

        let before = capture.snapshot
        let drained = expectation(description: "late callback drained")
        before.callback?(.init(hostname: "schedule.fixture.invalid", text: "192.0.2.197", interfaceIndex: 0, ttl: 30, added: true))
        try XCTUnwrap(before.queue).async { drained.fulfill() }
        await fulfillment(of: [drained], timeout: 1)
        XCTAssertEqual(capture.snapshot.closes, 1)
        XCTAssertEqual(capture.snapshot.messages, before.messages)
    }

    func testSupersessionBeforeDeadlineCancelsInsteadOfAdoptingAnswer() async throws {
        let capture = Capture(), clock = EndpointDeadlineTestScheduler()
        do {
            _ = try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: 0.1, now: clock.now, isCurrent: capture.isCurrent, event: capture.record,
                schedule: clock.fireOnNextTurn,
                query: { host, _, queue, receive in
                    receive(.init(hostname: host, text: "192.0.2.197", interfaceIndex: 0, ttl: 30, added: true))
                    queue.async { clock.advance(to: 0.03); capture.revoke() }
                    return { capture.didClose() }
                })
            XCTFail("Superseded collection adopted an answer")
        } catch { XCTAssertTrue(error is CancellationError) }
        XCTAssertEqual(capture.snapshot.closes, 1)
    }

    func testCancellationBeforeAdmissionNeverStartsQueryOrTimer() async throws {
        let capture = Capture()
        let admission = DispatchSemaphore(value: 0)
        let task = Task {
            // Release only after cancellation, so admission does not depend on
            // whether the task happens to begin before the test calls cancel().
            admission.wait()
            return try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
                deadline: now + 4, event: capture.record, query: { _, _, _, _ in
                    XCTFail("Cancelled collection entered its backend")
                    return { capture.didClose() }
                })
        }
        task.cancel()
        admission.signal()
        do { _ = try await task.value; XCTFail("Cancelled collection succeeded") }
        catch { XCTAssertTrue(error is CancellationError) }
        XCTAssertEqual(capture.snapshot.closes, 0)
    }

    func testUnavailableRegistrationDoesNotLeaveAnArmedTimer() async throws {
        let capture = Capture()
        let began = now
        let answers = try await TunnelEndpointDNSCollection.collect("schedule.fixture.invalid", path: path,
            deadline: now + 4, event: capture.record, query: { _, _, _, _ in nil })
        XCTAssertTrue(answers.isEmpty)
        XCTAssertLessThan(now - began, 0.5)
        XCTAssertEqual(capture.snapshot.closes, 0)
        XCTAssertEqual(capture.snapshot.messages.count, 2)
    }
}
