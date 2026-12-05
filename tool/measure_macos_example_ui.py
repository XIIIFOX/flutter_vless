#!/usr/bin/env python3
"""Compile an isolated Example entrypoint, or measure its foreground process."""

import argparse
import json
import os
from pathlib import Path
import signal
from statistics import median
import subprocess as sp
import time


ROOT = Path(__file__).resolve().parents[1]
MODES = (("off", 45), ("legacy", 45), ("limited", 180), ("off", 45))


def stage():
    library = ROOT / "example/lib"
    main = library / "main.dart"
    source = main.read_text(encoding="utf-8")
    imported = "import 'options.dart';"
    connected = """else if (st.connectionState == VlessConnectionState.connected)
                  _ConnectedProgressIndicator(),"""
    card = """  Widget _buildStatusCard() {
    return Card("""
    assert all(source.count(marker) == 1 for marker in (imported, connected, card))
    main.write_text(
        source.replace(imported, imported + "\nimport 'macos_example_ui_cpu.dart' show macCpuAnimationMode, macCpuStatusCard;")
        .replace(connected, """else if (st.connectionState == VlessConnectionState.connected &&
                    macCpuAnimationMode != 'off')
                  macCpuAnimationMode == 'legacy'
                      ? const LinearProgressIndicator()
                      : _ConnectedProgressIndicator(),""")
        .replace(card, card + "\n      key: macCpuStatusCard,"),
        encoding="utf-8",
    )
    fixture = ROOT / "tool/fixtures/macos_example_ui_cpu.dart"
    (library / fixture.name).write_text(fixture.read_text())
    if os.name == "nt":
        return
    window = ROOT / "example/macos/Runner/MainFlutterWindow.swift"
    swift = window.read_text()
    marker = "    super.awakeFromNib()"
    assert swift.count(marker) == 1
    window.write_text(swift.replace(marker, marker + """
    DispatchQueue.main.async {
      NSApp.activate(ignoringOtherApps: true)
      self.makeKeyAndOrderFront(nil)
    }"""))


def windows_foreground(pid):
    import ctypes
    from ctypes import wintypes

    ui = ctypes.windll.user32
    ui.FindWindowW.restype = wintypes.HWND
    ui.GetForegroundWindow.restype = wintypes.HWND
    window = wintypes.HWND(ui.FindWindowW("FLUTTER_RUNNER_WIN32_WINDOW", None))
    owner = wintypes.DWORD()
    ui.GetWindowThreadProcessId(window, ctypes.byref(owner))
    if owner.value != pid or not ui.IsWindowVisible(window) or ui.IsIconic(window):
        raise RuntimeError("The measured Windows Example has no visible, restored window")
    return ui.GetForegroundWindow() == window.value


def sample(pid):
    if os.name == "nt":
        import psutil
        process = psutil.Process(pid)
        times = process.cpu_times()
        return time.monotonic(), times.user + times.system, process.memory_info().rss
    value = sp.check_output(["ps", "-p", str(pid), "-o", "time=", "-o", "rss="], text=True)
    clock, memory = value.split()
    cpu = 0
    for part in clock.split(":"):
        cpu = cpu * 60 + float(part)
    return time.monotonic(), cpu, int(memory) * 1024


def measure(binary, mode, seconds, log, index):
    environment = {**os.environ, "FV_CPU_ANIMATION": mode}
    events = log
    if os.name == "nt":
        # A Release GUI process may have no stdout console.
        events = log.with_suffix(".frames.log")
        events.write_text("")
        environment["FV_CPU_FRAMES"] = str(events.resolve())
    with log.open("w") as stream:
        process = sp.Popen([str(binary)], env=environment, cwd=binary.parent,
                           stdout=stream, stderr=sp.STDOUT, start_new_session=True)
    try:
        startup = time.monotonic() + 35
        while f"FV_MAC_UI_READY={mode}" not in events.read_text():
            if process.poll() is not None or time.monotonic() >= startup:
                raise RuntimeError(f"Example UI did not start in {mode}. See {log.name}")
            time.sleep(0.25)
        time.sleep(5)
        started, previous_cpu, _ = sample(process.pid)
        previous_time = started
        windows = []
        for step in range(1, seconds // 5 + 1):
            time.sleep(max(0, started + step * 5 - time.monotonic()))
            now, cpu, memory = sample(process.pid)
            windows.append({"elapsed_s": now - started, "window_s": now - previous_time,
                            "cpu_percent": 100 * (cpu - previous_cpu) / (now - previous_time),
                            "rss_bytes": memory})
            if os.name == "nt":
                windows[-1]["win32_foreground"] = windows_foreground(process.pid)
            previous_time, previous_cpu = now, cpu
        frame_marker = "FV_MAC_UI_FRAMES="
        counters = [line.partition(frame_marker)[2].strip().split(",")
                    for line in events.read_text().splitlines() if frame_marker in line]
        # Windows can leave the lifecycle unset. Verify HWND visibility above
        # and require the measured frame rate for each mode on both platforms.
        allowed_states = ("resumed", "null") if os.name == "nt" else ("resumed",)
        if len(counters) < 3 or any(counter[2] not in allowed_states for counter in counters):
            raise RuntimeError(f"Example was inactive during {mode}. See {events.name}")
        first, last = counters[0], counters[-1]
        fps = (int(last[1]) - int(first[1])) / (int(last[0]) - int(first[0]))
        expected = {"off": (0.3, 5), "legacy": (25, 144), "limited": (8, 21)}[mode]
        if not expected[0] <= fps <= expected[1]:
            raise RuntimeError(f"The {mode} animation did not exhibit its expected frame rate: {fps:.2f}")
        early, late = windows[:6], windows[-6:]
        return {
            "mode": mode, "iteration": index, "seconds": seconds, "fps": fps,
            "early_cpu_percent": median(row['cpu_percent'] for row in early),
            "late_cpu_percent": median(row['cpu_percent'] for row in late),
            "peak_cpu_percent": max(row['cpu_percent'] for row in windows),
            "early_rss_mib": median(row['rss_bytes'] for row in early) / 2**20,
            "late_rss_mib": median(row['rss_bytes'] for row in late) / 2**20,
            "peak_rss_mib": max(row['rss_bytes'] for row in windows) / 2**20,
            "windows": windows,
        }
    finally:
        if process.poll() is None:
            if os.name == "nt":
                process.terminate()
            else:
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=6)
            except sp.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def run(binary, output):
    output.mkdir(parents=True, exist_ok=True)
    data = []
    for index, (mode, seconds) in enumerate(MODES, 1):
        result = measure(binary.resolve(), mode, seconds, output/f"{index}-{mode}.log", index)
        data.append(result)
        print(json.dumps({key: value for key, value in result.items() if key != "windows"}), flush=True)
        (output/"example-ui-cpu.json").write_text(json.dumps(data, indent=2) + "\n")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            platform = "Windows visible window" if os.name == "nt" else "macOS foreground"
            summary.write(f"### {platform} Example CPU and memory\n\n"
                          "Release app with controlled CONNECTED status and one counter update per second. "
                          "CPU is percentage of one logical core. Peaks use five-second windows.\n\n"
                          "| Mode | Seconds | FPS | Early CPU % | Late CPU % | Peak CPU % | Early RSS MiB | Late RSS MiB | Peak RSS MiB |\n"
                          "|---|---:|---:|---:|---:|---:|---:|---:|---:|\n")
            for row in data:
                summary.write(f"| {row['mode']} | {row['seconds']} | {row['fps']:.1f} | {row['early_cpu_percent']:.2f} | "
                              f"{row['late_cpu_percent']:.2f} | {row['peak_cpu_percent']:.2f} | {row['early_rss_mib']:.2f} | "
                              f"{row['late_rss_mib']:.2f} | {row['peak_rss_mib']:.2f} |\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", action="store_true", help="Prepare disposable checkout for release build")
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT/"build/macos-example-ui")
    args = parser.parse_args()
    if args.stage:
        stage()
    elif args.binary:
        run(args.binary, args.output)
    else:
        parser.error("--stage or --binary is required")
