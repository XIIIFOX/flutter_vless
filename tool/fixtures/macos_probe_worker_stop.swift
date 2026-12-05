import Foundation

/// One fixture worker and its quit call must both finish before the next
/// connection can use the process-wide HEV runtime.
final class ProbeWorkerStop: @unchecked Sendable {
    struct Result {
        let workerExited: Bool
        let quitFinished: Bool
        let quitPendingWhenWorkerExited: Bool
        var drained: Bool { workerExited && quitFinished }
    }

    private let worker = DispatchGroup()
    private let quit = DispatchGroup()
    private let quitQueue: DispatchQueue
    // The test driver requests stop on one thread. The two callbacks may
    // complete in either order on different threads.
    private var requested = false

    init(quitQueue: DispatchQueue = .global()) {
        self.quitQueue = quitQueue
        worker.enter()
    }

    func workerDidExit() { worker.leave() }

    func requestQuit(_ issue: @escaping @Sendable () -> Void) {
        guard !requested else { return }
        requested = true
        quit.enter()
        quitQueue.async {
            defer { self.quit.leave() }
            if self.worker.wait(timeout: .now()) == .timedOut { issue() }
        }
    }

    func wait(until deadline: DispatchTime) -> Result {
        precondition(requested)
        let exited = worker.wait(timeout: deadline) == .success
        let initiallyDone = quit.wait(timeout: .now()) == .success
        return Result(workerExited: exited,
                      quitFinished: initiallyDone || quit.wait(timeout: deadline) == .success,
                      quitPendingWhenWorkerExited: exited && !initiallyDone)
    }
}
