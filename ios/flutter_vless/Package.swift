// swift-tools-version: 5.9

import PackageDescription
import Foundation

let xrayReleaseTag = "xray-ios-v26.11.9-r2"
let xrayChecksum = "21c204b77d1315a73137c273edcfc13c0fe77c20c825907280dbabba50d5fb0f"
let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let xrayPackageLocalPath = "XRay.xcframework"
let xrayRepoLocalPath = "../XRay.xcframework"
let xrayPackageLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayPackageLocalPath).path
let xrayRepoLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayRepoLocalPath).standardized.path
let xrayEnv = ProcessInfo.processInfo.environment
let xrayBinaryURL = xrayEnv["FLUTTER_VLESS_XRAY_URL"] ?? "https://github.com/XIIIFOX/flutter_vless/releases/download/\(xrayReleaseTag)/XRay.xcframework.zip"
let xrayBinaryChecksum = xrayEnv["FLUTTER_VLESS_XRAY_CHECKSUM"] ?? xrayChecksum
let xrayBinaryTarget: Target
let localXrayPath: String?

if FileManager.default.fileExists(atPath: xrayPackageLocalAbsolutePath) {
    localXrayPath = xrayPackageLocalAbsolutePath
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayPackageLocalPath)
} else if FileManager.default.fileExists(atPath: xrayRepoLocalAbsolutePath) {
    localXrayPath = xrayRepoLocalAbsolutePath
    xrayBinaryTarget = .binaryTarget(name: "XRay", path: xrayRepoLocalPath)
} else {
    localXrayPath = nil
    xrayBinaryTarget = .binaryTarget(name: "XRay", url: xrayBinaryURL, checksum: xrayBinaryChecksum)
}

// Avoid weak definitions inside an extension shadowing the SDK's exports.
// Preserve compatibility with local SDKs missing any of these entry points.
func xrayExports(_ names: [String]) -> Bool {
    guard let localXrayPath else { return xrayBinaryChecksum == xrayChecksum }
    return ["ios-arm64", "ios-arm64_x86_64-simulator"].allSatisfy { slice in
        let path = localXrayPath + "/\(slice)/XRay.framework/Headers/XRay.objc.h"
        guard let header = try? String(contentsOfFile: path, encoding: .utf8) else { return false }
        return names.allSatisfy { header.contains($0 + "(") }
    }
}
// Only the matching local SDK has the packet-tunnel entry point. The
// checksum-pinned r2 archive remains compatible with ordinary SOCKS UDP.
let hasTunnelUDP = localXrayPath != nil && xrayExports(["XRayEnablePacketTunnelUDPV1"])
let hasCompleteCore = xrayExports([
    "XRayCheckPrivate", "XRayRoutingCapability", "XRayCheckRoutingPrivate", "XRayStartRoutingPrivate",
    "XRayDarwinInterfaceBindingCapability", "XRayGeodataLifetimeCapability", "XRayXdriveLifetimeCapability",
    "XRayBalancerDiagnosticsCapability", "XRayStartBalancerDiagnosticsPrivate", "XRayReadBalancerDiagnostics"
])

let package = Package(
    name: "flutter_vless",
    platforms: [
        .iOS("15.0")
    ],
    products: [
        .library(name: "flutter-vless-controls", targets: ["flutter_vless_privacy"]),
        .library(name: "flutter-vless", targets: ["flutter_vless"]),
        .library(name: "flutter-vless-tunnel-support", targets: ["flutter_vless_tunnel_support"])
    ],
    dependencies: [
        .package(name: "FlutterFramework", path: "../FlutterFramework")
    ],
    targets: [
        .binaryTarget(name: "HevSocks5Tunnel", path: "Vendor/HevSocks5Tunnel.xcframework"),
        .target(
            name: "Tun2SocksKitC",
            path: "Vendor/Tun2SocksKit/Sources/Tun2SocksKitC",
            publicHeadersPath: "."
        ),
        .target(
            name: "Tun2SocksKit",
            dependencies: ["HevSocks5Tunnel", "Tun2SocksKitC"],
            path: "Vendor/Tun2SocksKit/Sources/Tun2SocksKit"
        ),
        .target(
            name: "flutter_vless_core_compat",
            publicHeadersPath: "include",
            cSettings: hasCompleteCore ? [.define("FLVLESS_COMPLETE_CORE")] : []
        ),
        .target(
            name: "flutter_vless",
            dependencies: [
                .product(name: "FlutterFramework", package: "FlutterFramework"),
                "flutter_vless_privacy",
                "flutter_vless_core_compat",
                "XRay"
            ],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(
            name: "flutter_vless_privacy",
            linkerSettings: [.linkedFramework("Security")]
        ),
        .target(
            name: "flutter_vless_tunnel_support",
            dependencies: [
                "flutter_vless_privacy",
                "flutter_vless_core_compat",
                "XRay",
                "HevSocks5Tunnel",
                "Tun2SocksKit"
            ],
            swiftSettings: hasTunnelUDP ? [.define("FLVLESS_IOS_UDP")] : [],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        xrayBinaryTarget,
        .testTarget(
            name: "flutter_vless_tunnel_supportTests",
            dependencies: ["flutter_vless_tunnel_support"]
        )
    ]
)
