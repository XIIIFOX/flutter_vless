// swift-tools-version: 5.9

import PackageDescription
import Foundation

let xrayReleaseTag = "xray-macos-v26.12.22-r1"
let xrayChecksum = "e5d778e113115835d272fe8a0343aa3c76a2b3bfbe4518d01a71a6643389f78e"
let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let xrayPackageLocalPath = "XRay.xcframework"
let xrayRepoLocalPath = "../XRay.xcframework"
let xrayPackageLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayPackageLocalPath).path
let xrayRepoLocalAbsolutePath = packageDirectory.appendingPathComponent(xrayRepoLocalPath).standardized.path
let xrayEnv = ProcessInfo.processInfo.environment
let xrayBinaryURL = xrayEnv["FLUTTER_VLESS_MACOS_FRAMEWORK_URL"] ?? "https://github.com/XIIIFOX/flutter_vless/releases/download/\(xrayReleaseTag)/XRay.xcframework.zip"
let xrayBinaryChecksum = xrayEnv["FLUTTER_VLESS_MACOS_FRAMEWORK_SHA256"] ?? xrayChecksum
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

// In a CocoaPods host + SwiftPM tunnel, a weak definition inside the
// executable can shadow the real function in the plugin's dynamic library.
// Link directly if the pinned SDK or the selected local SDK exports the ABI.
func xrayExports(_ names: [String]) -> Bool {
    guard let localXrayPath else { return xrayBinaryChecksum == xrayChecksum }
    let path = localXrayPath + "/macos-arm64_x86_64/Headers/XRay.objc.h"
    guard let header = try? String(contentsOfFile: path, encoding: .utf8) else { return false }
    return names.allSatisfy { header.contains($0 + "(") }
}
let hasDesktopPolicy = xrayExports(["XRaySetDesktopVPNMemoryLimit", "XRayRefreshDesktopMemoryLimit"])
let hasCompleteCore = xrayExports([
    "XRayCheckPrivate", "XRayRoutingCapability", "XRayCheckRoutingPrivate", "XRayStartRoutingPrivate",
    "XRayDarwinInterfaceBindingCapability", "XRayGeodataLifetimeCapability", "XRayXdriveLifetimeCapability",
    "XRayBalancerDiagnosticsCapability", "XRayStartBalancerDiagnosticsPrivate", "XRayReadBalancerDiagnostics"
])

// Override 0 selects the older kit and 1 selects a locally built HEV.
let hardenedHEV = xrayEnv["FLUTTER_VLESS_MACOS_HARDENED_HEV"]
guard hardenedHEV == nil || hardenedHEV == "0" || hardenedHEV == "1" else {
    fatalError("FLUTTER_VLESS_MACOS_HARDENED_HEV must be 0 or 1")
}
let candidateHEVPath = "CandidateHEV/HevSocks5Tunnel.xcframework"
let hevPackages: [Package.Dependency]
let hevDependencies: [Target.Dependency]
let hevTargets: [Target]
let hevSwiftSettings: [SwiftSetting]
if hardenedHEV == "0" {
    hevPackages = [.package(url: "https://github.com/EbrahimTahernejad/Tun2SocksKit", exact: "5.15.0")]
    hevDependencies = [.product(name: "Tun2SocksKit", package: "Tun2SocksKit")]
    hevTargets = []
    hevSwiftSettings = []
} else {
    hevPackages = []
    hevDependencies = [.target(name: "HevSocks5Tunnel")]
    if hardenedHEV == "1" {
        hevSwiftSettings = [.define("FLUTTER_VLESS_MACOS_HARDENED_HEV")]
        let candidateInfo = packageDirectory.appendingPathComponent(candidateHEVPath + "/Info.plist")
        guard FileManager.default.fileExists(atPath: candidateInfo.path) else {
            fatalError("FLUTTER_VLESS_MACOS_HARDENED_HEV=1 requires \(candidateHEVPath) built with the MTU capability")
        }
        hevTargets = [.binaryTarget(name: "HevSocks5Tunnel", path: candidateHEVPath)]
    } else {
        // The universal archive includes the MTU and session-buffer changes
        // plus UDP recovery. The published r2 archive lacks the latter.
        hevSwiftSettings = [
            .define("FLUTTER_VLESS_MACOS_HARDENED_HEV"),
            .define("FLUTTER_VLESS_MACOS_HEV_UDP_RECOVERY")
        ]
        hevTargets = [.binaryTarget(name: "HevSocks5Tunnel", path: "Vendor/HevSocks5Tunnel.xcframework")]
    }
}

let desktopXrayPolicy = xrayEnv["FLUTTER_VLESS_MACOS_DESKTOP_XRAY_POLICY"] == "1"
var desktopXraySettings: [SwiftSetting] = desktopXrayPolicy ? [.define("FLUTTER_VLESS_MACOS_DESKTOP_XRAY_POLICY")] : []
if xrayEnv["FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS"] == "1" {
    desktopXraySettings.append(.define("FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS"))
}

let package = Package(
    name: "flutter_vless_macos",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .library(name: "flutter-vless-controls", targets: ["flutter_vless_macos_privacy"]),
        .library(name: "flutter-vless-macos", targets: ["flutter_vless_macos"]),
        .library(name: "flutter-vless-macos-tunnel-support", targets: ["flutter_vless_macos_tunnel_support"])
    ],
    dependencies: hevPackages,
    targets: [
        .target(
            name: "flutter_vless_macos_core_compat",
            exclude: hasDesktopPolicy ? ["DesktopMemoryPolicy.m"] : [],
            publicHeadersPath: "include",
            cSettings: hasCompleteCore ? [.define("FLVLESS_COMPLETE_CORE")] : []
        ),
        .target(
            name: "flutter_vless_macos",
            dependencies: [
                "XRay",
                "CXRay",
                "flutter_vless_macos_privacy",
                "flutter_vless_macos_core_compat"
            ],
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(
            name: "flutter_vless_macos_tunnel_support",
            dependencies: [
                "XRay",
                "CXRay",
                "flutter_vless_macos_privacy",
                "flutter_vless_macos_core_compat"
            ] + hevDependencies,
            swiftSettings: hevSwiftSettings + desktopXraySettings,
            linkerSettings: [
                .linkedLibrary("resolv")
            ]
        ),
        .target(name: "flutter_vless_macos_privacy", linkerSettings: [.linkedFramework("Security")]),
        .target(
            name: "CXRay",
            dependencies: ["XRay"],
            publicHeadersPath: "include"
        ),
        .testTarget(
            name: "flutter_vless_macos_tunnel_supportTests",
            dependencies: ["flutter_vless_macos_tunnel_support"]
        ),
        xrayBinaryTarget
    ] + hevTargets
)
