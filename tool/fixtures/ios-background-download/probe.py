#!/usr/bin/env python3
"""Verify a system download while the iOS simulator app process is suspended.

Requires Xcode's iOS simulator and the xcodeproj Ruby gem shipped with
CocoaPods. Creates and removes a separate simulator and a loopback HTTP server.
No packet tunnel or external network endpoint is used.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time

BUNDLE = "io.fluttervless.qualification.bgtransport"
CHUNK = 256 * 1024
COUNT = 128
WARMUP_CHUNKS = 4
PERIOD_S = 0.24
XCODE_PROJECT = """
require 'xcodeproj'
p = Xcodeproj::Project.new('BackgroundProof.xcodeproj')
t = p.new_target(:application, 'BGProof', :ios, '18.0')
t.add_file_references([p.main_group.new_file('BGProof.swift')])
t.build_configurations.each do |config|
  config.build_settings.merge!(
    'PRODUCT_BUNDLE_IDENTIFIER' => 'io.fluttervless.qualification.bgtransport',
    'INFOPLIST_FILE' => 'Info.plist', 'SWIFT_VERSION' => '5.0',
    'PRODUCT_NAME' => 'BGProof', 'GENERATE_INFOPLIST_FILE' => 'NO',
    'TARGETED_DEVICE_FAMILY' => '1', 'SUPPORTED_PLATFORMS' => 'iphonesimulator')
end
p.save
"""


def run(*args, cwd=None, timeout=60):
    result = subprocess.run(args, cwd=cwd, timeout=timeout, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stdout[-2500:]}")
    return result.stdout.strip()


def simctl(*args, timeout=60):
    return run("xcrun", "simctl", *args, timeout=timeout)


def receipt(path, predicate, timeout=20):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            data = json.loads(path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(0.12)
            continue
        if predicate(data):
            return data
        time.sleep(0.12)
    raise RuntimeError(f"Timed out waiting for {path.name}")


class Origin:
    def __init__(self):
        self.warmup = threading.Event()
        self.client_stopped = threading.Event()
        self.complete = threading.Event()
        self.path = "/qualification/" + secrets.token_urlsafe(24)
        self.written = 0
        self.digest = hashlib.sha256()

    def serve(self, req):
        if req.path != self.path:
            req.send_error(404)
            return
        req.send_response(200)
        req.send_header("Content-Length", str(CHUNK * COUNT))
        req.send_header("Content-Type", "application/octet-stream")
        req.send_header("Cache-Control", "no-store")
        req.end_headers()
        for chunk_index in range(COUNT):
            if chunk_index == WARMUP_CHUNKS:
                self.warmup.set()
                if not self.client_stopped.wait(25):
                    return
            data = bytes([chunk_index]) * CHUNK
            req.wfile.write(data)
            req.wfile.flush()
            self.written += len(data)
            self.digest.update(data)
            time.sleep(PERIOD_S)
        self.complete.set()

    def server(self):
        origin = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                origin.serve(self)

            def log_message(self, *_):
                pass
        return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def build(root, device, url):
    shutil.copyfile(Path(__file__).with_name("BGProof.swift"), root / "BGProof.swift")
    metadata = dict(CFBundleIdentifier=BUNDLE, CFBundleExecutable="BGProof",
                    CFBundleName="BGProof", CFBundlePackageType="APPL",
                    CFBundleShortVersionString="1.0", CFBundleVersion="1",
                    LSRequiresIPhoneOS=True, UILaunchScreen={}, FVProofOrigin=url,
                    NSAppTransportSecurity={"NSAllowsLocalNetworking": True})
    (root / "Info.plist").write_bytes(plistlib.dumps(metadata))
    run("ruby", "-e", XCODE_PROJECT, cwd=root)
    run("xcodebuild", "-project", "BackgroundProof.xcodeproj", "-scheme", "BGProof",
        "-configuration", "Release", "-sdk", "iphonesimulator",
        "-destination", "id=" + device, "-derivedDataPath", "derived", "build",
        cwd=root, timeout=300)
    return root / "derived/Build/Products/Release-iphonesimulator/BGProof.app"


def run_phase(device, app, origin):
    simctl("install", device, str(app))
    pid = int(simctl("launch", device, BUNDLE).rsplit(": ", 1)[1])
    app_command = run("ps", "-p", str(pid), "-o", "command=")
    if f"/{device.lower()}/" not in app_command.lower() or "/BGProof.app/BGProof" not in app_command:
        raise RuntimeError("Simulator process ownership check failed")
    docs = Path(simctl("get_app_container", device, BUNDLE, "data")) / "Documents"
    if not origin.warmup.wait(45):
        raise RuntimeError("Background receiver did not request the local origin")
    simctl("launch", device, "com.apple.Preferences")
    lifecycle = receipt(docs / "lifecycle.json", lambda d: "background" in d["events"])
    os.kill(pid, signal.SIGSTOP)
    try:
        stop_at = time.monotonic()
        state = run("ps", "-p", str(pid), "-o", "state=")
        if "T" not in state or origin.written != WARMUP_CHUNKS * CHUNK:
            raise RuntimeError("Transfer did not pause at the control boundary")
        origin.client_stopped.set()
        if not origin.complete.wait(50):
            raise RuntimeError("Background receiver did not finish while host was stopped")
        final_state = run("ps", "-p", str(pid), "-o", "state=")
        if "T" not in final_state or (docs / "receipt.json").exists():
            raise RuntimeError("Host resumed before the transfer finished")
        stopped_seconds = time.monotonic() - stop_at
    finally:
        if run("ps", "-p", str(pid), "-o", "command=") == app_command:
            os.kill(pid, signal.SIGCONT)
    resumed = int(simctl("launch", device, BUNDLE).rsplit(": ", 1)[1])
    result = receipt(docs / "receipt.json", lambda d: "sha256" in d)
    if (resumed != pid or result["http"] != 200 or
            result["bytes"] != origin.written or origin.written != COUNT * CHUNK or
            result["sha256"] != origin.digest.hexdigest()):
        raise RuntimeError("Foreground completion receipt differs from the full origin payload")
    return dict(real_vpn=False, events_before_stop=lifecycle["events"],
                http_status=result["http"], verified_receiver_bytes=result["bytes"],
                origin_written_bytes=origin.written,
                origin_written_before_stop_bytes=WARMUP_CHUNKS * CHUNK,
                origin_additional_bytes_while_host_suspended=(COUNT-WARMUP_CHUNKS) * CHUNK,
                suspended_seconds=round(stopped_seconds, 3),
                stopped_state_after_origin_completed=final_state,
                host_pid_stable_after_resume=True, sha256=result["sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, help="Installed iOS Simulator runtime identifier")
    parser.add_argument("--device-type", default="com.apple.CoreSimulator.SimDeviceType.iPhone-17")
    parser.add_argument("--output", type=Path, required=True, help="Destination of sanitized JSON receipt")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists")
    device = simctl("create", "FlutterVless background transfer qualification",
                    args.device_type, args.runtime)
    origin = Origin()
    try:
        simctl("boot", device)
        simctl("bootstatus", device, "-b", timeout=360)
        with tempfile.TemporaryDirectory() as tmp, origin.server() as server:
            url = f"http://127.0.0.1:{server.server_port}" + origin.path
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                app = build(Path(tmp), device, url)
                report = run_phase(device, app, origin)
            finally:
                server.shutdown()
    finally:
        try:
            simctl("shutdown", device)
        finally:
            simctl("delete", device)
    report.update(runtime=args.runtime, simulator_type=args.device_type,
                  simulator_removed=True, local_origin_stopped=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Verified {report['verified_receiver_bytes']:,} bytes; wrote {args.output}")


if __name__ == "__main__":
    main()
