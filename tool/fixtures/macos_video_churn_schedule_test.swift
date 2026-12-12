import Foundation

@main
struct VideoChurnScheduleTest {
    static func checkSlowObserver() throws {
        let worker = VideoProfileQueue<Int>()
        let started = DispatchSemaphore(value: 0)
        let release = DispatchSemaphore(value: 0)
        worker.submit {
            started.signal()
            return release.wait(timeout: .now() + 5) == .success ? 1 : -1
        }
        precondition(started.wait(timeout: .now() + 5) == .success)
        // Neither an ongoing walk nor a queued threshold may block a sample.
        worker.submit { 2 }
        let whileWalking = try worker.takeCompleted()
        precondition(whileWalking.isEmpty)
        release.signal()
        let completed = try worker.takeCompleted(waitForAll: true)
        precondition(completed == [1, 2])
        enum ObservationFailure: Error { case unreadable }
        worker.submit { throw ObservationFailure.unreadable }
        do {
            _ = try worker.takeCompleted(waitForAll: true)
            preconditionFailure("A failed region walk must fail the run")
        } catch ObservationFailure.unreadable {}
    }

    static func main() throws {
        try checkSlowObserver()
        let start = VideoChurnSchedule.burstStarts
        precondition(start == [3300, 3420, 3551])
        precondition(VideoChurnSchedule.phase(at: 3551).0 == "video_burst")
        precondition(VideoChurnSchedule.phase(at: 3571).0 == "video_after_bursts")
        precondition(VideoChurnSchedule.phase(at: 3600).0 == "post_video_observation")
        let fixed = (-1...3660).compactMap { VideoChurnSchedule.fixedProfile(at: $0) }
        precondition(fixed.count == 16 && Set(fixed).count == 16)

        var watch = VideoFootprintWatch()
        var hits: [String: Int] = [:]
        let mib = Int64(1048576)
        for t in 0...3660 {
            var bytes = 30 * mib
            if (1300..<1400).contains(t) { bytes += VideoChurnSchedule.fieldGrowth }
            if t >= 3300 { bytes += Int64(min((t - 3300) / 10, 18)) * mib }
            if t == 3530 { bytes += VideoChurnSchedule.fieldGrowth }
            let point = VideoFootprintPoint(time: Double(t) + 0.001, bytes: bytes)
            for event in watch.record(point, at: t) {
                precondition(hits.updateValue(t, forKey: event.label) == nil)
                precondition(event.delta >= event.limit)
                if event.scope.contains("rolling50") {
                    precondition(abs(point.time - event.source.time - 50) < 0.001)
                }
            }
        }
        precondition(hits["early_rise17"] == 1300)
        precondition(hits["pre_rise17"] == 3480)
        precondition(hits["rise17"] == 3530)
        precondition(hits.count == 12)
        precondition(watch.preburst?.bytes == 30 * mib)
        print("PASS nonblocking VM observer, phased profiles and independent growth triggers")
    }
}
