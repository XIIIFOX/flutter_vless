"""Inspect the built Example and its packet tunnel without starting either."""

import hashlib
import json
import platform
import plistlib
import subprocess
import sys
from pathlib import Path


DESKTOP = ("XRaySetDesktopVPNMemoryLimit", "XRayRefreshDesktopMemoryLimit")
MTU = "hev_socks5_tunnel_flutter_vless_max_mtu"
UDP_RECOVERY = "hev_socks5_tunnel_flutter_vless_udp_recovery"
CAPABILITIES = (
    "XRayCheckPrivate", "XRayCheckRoutingPrivate", "XRayStartRoutingPrivate",
    "XRayRoutingCapability", "XRayDarwinInterfaceBindingCapability",
    "XRayGeodataLifetimeCapability", "XRayXdriveLifetimeCapability",
    "XRayBalancerDiagnosticsCapability", "XRayStartBalancerDiagnosticsPrivate",
    "XRayReadBalancerDiagnostics",
)


def bindings(nm, linked, imports, required):
    """Only allow imports from an inspected image that defines the function."""
    result = {}
    for name in (*required, *CAPABILITIES):
        lines = [line for line in nm if "_" + name in line.split()]
        if not lines and name not in required:
            continue  # A Release linker may remove unused capabilities.
        if len(lines) != 1 or "weak" in lines[0].lower():
            raise ValueError(f"{name} needs a single strong binding, found {lines}")
        if "(__TEXT,__text)" in lines[0]:
            result[name] = "defined"
        elif (name in imports and "(undefined) external" in lines[0]
              and "(from flutter_vless_macos)" in lines[0]
              and "flutter_vless_macos.framework/" in linked):
            result[name] = imports[name]
        else:
            raise ValueError(f"Unverified binding for {name}: {lines[0]}")
    return result


def bundle_info(bundle):
    return plistlib.loads((bundle / "Contents/Info.plist").read_bytes())


def executable(bundle):
    return bundle / "Contents/MacOS" / bundle_info(bundle)["CFBundleExecutable"]


def inspect(app):
    provider = app / "Contents/PlugIns/XrayTunnel.appex"
    build = bundle_info(app)["CFBundleVersion"]
    if not build or bundle_info(provider)["CFBundleVersion"] != build:
        raise ValueError("The packet tunnel and Example have different build numbers")
    framework = Path("Contents/Frameworks/flutter_vless_macos.framework/flutter_vless_macos")
    arch = platform.machine()

    def inspect_binary(binary, required, imports):
        args = ["-arch", arch, str(binary)]
        linked = subprocess.check_output(["otool", "-L", *args], text=True)
        nm = subprocess.check_output(["xcrun", "nm", "-m", *args], text=True)
        symbols = [s for s in nm.splitlines() if "_XRay" in s or MTU in s or UDP_RECOVERY in s]
        found = bindings(symbols, linked, imports, required)
        return dict(binary=str(binary.relative_to(app)), strong_symbols=list(required),
                    sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), bindings=found)

    host_lib = app / framework
    host = inspect_binary(host_lib if host_lib.is_file() else executable(app), DESKTOP, {})
    imports = {}
    if host_lib.is_file():
        embedded = provider / framework
        if embedded.is_file() and embedded.read_bytes() != host_lib.read_bytes():
            raise ValueError("The provider embeds a different flutter_vless_macos image")
        imports = {name: host["binary"] for name in host["bindings"]}
    tunnel = inspect_binary(executable(provider), (*DESKTOP, MTU, UDP_RECOVERY), imports)
    return dict(arch=arch, build=build, host=host, provider=tunnel)


if __name__ == "__main__":
    app, = Path(sys.argv[1]).glob("*.app")
    print(json.dumps(inspect(app), indent=2))
