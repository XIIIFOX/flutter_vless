import Foundation

@main
struct ProbeWorkerStopTest {
    // Gates let the test choose event order. Timeouts bound each failure.
    private static let timeout = DispatchTimeInterval.seconds(3)

    static func main() {
        workerExitsBeforeQuitReturns()
        quitReturnsBeforeWorkerExits()
        naturallyExitedWorkerSkipsQuit()
        freshGenerationHasIndependentResources()
        print("PASS macOS fixture waits for worker exit and quit return")
    }

    private static func workerExitsBeforeQuitReturns() {
        let owner = ProbeWorkerStop()
        let entered = DispatchSemaphore(value: 0)
        let allowReturn = DispatchSemaphore(value: 0)
        owner.requestQuit {
            entered.signal()
            precondition(allowReturn.wait(timeout: .now() + timeout) == .success)
        }
        precondition(entered.wait(timeout: .now() + timeout) == .success)
        owner.workerDidExit()
        owner.requestQuit { preconditionFailure("Quit ran twice for one generation") }
        let pending = owner.wait(until: .now())
        precondition(pending.workerExited && !pending.quitFinished && !pending.drained)
        precondition(pending.quitPendingWhenWorkerExited)
        allowReturn.signal()
        precondition(owner.wait(until: .now() + timeout).drained)
    }

    private static func quitReturnsBeforeWorkerExits() {
        let queue = DispatchQueue(label: "test.fixture.quit-first")
        let owner = ProbeWorkerStop(quitQueue: queue)
        owner.requestQuit {}
        queue.sync {}
        let result = owner.wait(until: .now())
        precondition(result.quitFinished && !result.workerExited && !result.drained)
        owner.workerDidExit()
        precondition(owner.wait(until: .now() + timeout).drained)
    }

    private static func naturallyExitedWorkerSkipsQuit() {
        let owner = ProbeWorkerStop()
        owner.workerDidExit()
        owner.requestQuit { preconditionFailure("Quit used an already stopped worker") }
        precondition(owner.wait(until: .now() + timeout).drained)
    }

    private static func freshGenerationHasIndependentResources() {
        for _ in 0..<2 {
            let owner = ProbeWorkerStop()
            owner.requestQuit { owner.workerDidExit() }
            precondition(owner.wait(until: .now() + timeout).drained)
        }
    }
}
