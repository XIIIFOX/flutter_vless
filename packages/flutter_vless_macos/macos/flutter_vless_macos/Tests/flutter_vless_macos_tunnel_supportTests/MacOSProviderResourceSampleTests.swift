#if FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS
import Darwin
import XCTest
@testable import flutter_vless_macos_tunnel_support

final class MacOSProviderResourceSampleTests: XCTestCase {
    func testReadsCurrentResidentBytesAndCumulativeProcessMicroseconds() throws {
        let start = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID)
        let first = try XCTUnwrap(MacOSProviderResourceSample.current())
        let second = try XCTUnwrap(MacOSProviderResourceSample.current())
        let end = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID)
        XCTAssertGreaterThan(first.residentBytes, 0)
        XCTAssertGreaterThanOrEqual(second.cpuMicroseconds, first.cpuMicroseconds)
        // The two Darwin APIs round independently.
        XCTAssertGreaterThanOrEqual(first.cpuMicroseconds + 1_000, Int64(start / 1_000))
        XCTAssertLessThanOrEqual(second.cpuMicroseconds, Int64(end / 1_000) + 1_000)
    }
}
#endif
