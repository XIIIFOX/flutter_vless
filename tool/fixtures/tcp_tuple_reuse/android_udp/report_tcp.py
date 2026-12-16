"""Use the original six-wave TCP validator and keep the UDP overlay as a separate arm."""
import argparse
import importlib.util
import json
from pathlib import Path
import re

from build import BASE, CANDIDATE_HASH, NATIVE
from report import check, write


def analyze(data, number):
    check(data["arm"] == "candidate" and data.get("worker_sha256") == CANDIDATE_HASH,
          "wrong candidate")
    check(re.fullmatch(r"[a-f0-9]{64}", data["apk_sha256"]), "APK identity")
    check("verifiedBytes" not in data, "expected TCP churn")
    spec = importlib.util.spec_from_file_location("tcp_check", BASE / "report_ws.py")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    # This private instance extends the allow-list without changing the controls.
    validator.ARMS += ("candidate",)
    trial, windows, waves = validator.analyze(data, number)
    trial.update(apk_sha256=data["apk_sha256"], tun_sha256=CANDIDATE_HASH,
                 xray_sha256=NATIVE["libxray.so"])
    for row in windows + waves:
        row["arm"] = "candidate"
    try:
        validator.candidate_checks(trial, windows)
    except ValueError as exc:
        trial.update(passed=False, failure=str(exc))
    else:
        trial.update(passed=True, failure="")
    return trial, windows, waves


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("receipts", type=Path, nargs="+")
    args = parser.parse_args()
    trials, intervals, groups, observed = [], [], [], set()
    for index, path in enumerate(args.receipts, start=1):
        data = json.loads(path.read_text())
        trial, windows, waves = analyze(data, index)
        timing = (data["samples"][0]["ns"], data["samples"][-1]["ns"])
        check(timing not in observed, "duplicate trial")
        observed.add(timing)
        trials.append(trial)
        intervals.extend(windows)
        groups.extend(waves)
        print(path.stem, trial["passed"], "TCP fresh/reused", trial["fresh_ok"], trial["repeat_ok"],
              "timeouts", trial["connect_timeouts"], "other", trial["other_errors"],
              "CPU", trial["vpn_cpu_pct"], trial["vpn_peak_1s_pct"])
    args.out.mkdir(parents=True, exist_ok=True)
    for suffix, rows in (("trials", trials), ("windows", intervals), ("waves", groups)):
        write(args.out / f"android-tcp-candidate-{suffix}.csv", rows)
    if not all(t["passed"] for t in trials):
        raise SystemExit("Failed TCP trials retained in evidence")


if __name__ == "__main__":
    main()
