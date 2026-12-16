"""Short diagnostic control, separate from the unmodified hour. Never collect raw service logs."""
import json
import os
from pathlib import Path
import re
import sys
import time

import runtime_release_hour as hour

OUT = Path("build/windows-hour")
ROLES = ("xray", "tun2socks")


def replace_once(text, old, new):
    assert text.count(old) == 1, "The Release probe changed, recheck instrumentation"
    return text.replace(old, new)


def instrument(text):
    # Only the two serving workers. Leave stats queries and preflight processes alone.
    text = replace_once(text, "  std::vector<HANDLE> inherited{null};", r'''
  std::vector<HANDLE> inherited{null};
  HANDLE trace = INVALID_HANDLE_VALUE;
  const bool bridge = exe.filename() == L"tun2socks.exe";
  const bool core = !arguments.empty() && arguments[0] == L"run" && exe.filename() == L"xray.exe";
  if (bridge || core) {
    trace = CreateFileW(bridge ? L"tun2socks.gc" : L"xray.gc", GENERIC_WRITE, FILE_SHARE_READ,
                        &security, CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY, nullptr);
    if (trace != INVALID_HANDLE_VALUE) {
      startup.StartupInfo.hStdError = trace;
      inherited.push_back(trace);
    }
  }''')
    text = replace_once(text, "  bool ok = attributes && job_ready && CreateProcessW", r'''
  if (trace != INVALID_HANDLE_VALUE) {
    constexpr wchar_t diagnostic[] = L"GODEBUG=gctrace=1,scavtrace=1";
    environment.insert(environment.begin(), diagnostic, diagnostic + sizeof(diagnostic)/sizeof(wchar_t));
  }
  bool ok = attributes && job_ready && CreateProcessW''')
    return replace_once(text, "  if (initialized) DeleteProcThreadAttributeList(startup.lpAttributeList);",
                        "  if (trace != INVALID_HANDLE_VALUE) CloseHandle(trace);\n"
                        "  if (initialized) DeleteProcThreadAttributeList(startup.lpAttributeList);")


def prepare():
    # Build exactly one alternate translation unit in the disposable output tree.
    source = Path("packages/flutter_vless_windows/windows/native_runtime.cpp").read_text(encoding="utf-8")
    (OUT/"gc_native.cpp").write_text(instrument(source), encoding="utf-8")
    batch = Path("tool/windows/build_runtime_probe.cmd").read_text(encoding="utf-8")
    (OUT/"gc_build.cmd").write_text(replace_once(batch, r'"%S%\native_runtime.cpp"', r'"%OUT%\gc_native.cpp"'))


def extract(raw):
    # The trace stream can include other stderr. Retain numeric GC data only.
    records = []
    pos = 0
    for line in raw.splitlines(keepends=True):
        pos += len(line)
        match = re.search(rb"^gc (\d+) @([\d.]+)s .*? ms cpu, (\d+)->(\d+)->(\d+) MB, (\d+) MB goal", line)
        if match:
            records.append(dict(end=pos, cycle=int(match[1]), age_s=float(match[2]),
                                begin_mib=int(match[3]), end_mib=int(match[4]),
                                live_mib=int(match[5]), goal_mib=int(match[6]), forced=b"(forced)" in line))
        match = re.search(rb"^scav (\d+) KiB work \(bg\), (\d+) KiB work \(eager\), (\d+) KiB (?:now|total), (\d+)% util", line)
        if match:
            records.append(dict(end=pos, background_kib=int(match[1]), eager_kib=int(match[2]),
                                released_kib=int(match[3]), utilization=int(match[4])))
    return records


def run():
    assert sys.argv[1:] == ["measure"]
    sys.argv[1:] = ["--mode", "vpn", "--directory", str(OUT)]
    hour.HOUR = 180
    sample = hour.soak.sample

    def observe(workers, start, payload_bytes, **kw):
        row = sample(workers, start, payload_bytes, **kw)
        for role in ROLES:
            data = row["processes"][role]
            data["age_s"] = time.time() - workers[role].create_time()
            path = OUT/(role+".gc")
            data["trace_bytes"] = path.stat().st_size if path.exists() else 0
        return row

    hour.soak.sample = observe
    try:
        hour.main()
    finally:
        if (OUT/"hour-results.json").is_file():
            (OUT/"hour-results.json").rename(OUT/"control-results.json")
        traces = {}
        for role in ROLES:
            path = OUT/(role+".gc")
            if path.exists():
                traces[role] = extract(path.read_bytes())
                path.unlink()
        (OUT/"gc-results.json").write_text(json.dumps(traces))
    for role in ROLES:
        assert any("live_mib" in item for item in traces[role]), "GC trace missing"
        assert any("released_kib" in item for item in traces[role]), "Scavenger trace missing"


if __name__ == "__main__":
    if not (__debug__ and os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true"
            and os.getenv("GITHUB_REF") == "refs/heads/fr/macos-connected-progress-cpu"
            and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and os.getenv("RUNNER_ARCH") == "X64"):
        raise SystemExit("Use disposable Windows Actions runners only")
    if sys.argv[1:] == ["prepare"]:
        prepare()
    else:
        run()
