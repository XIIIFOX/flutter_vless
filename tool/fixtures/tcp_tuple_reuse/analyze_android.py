"""Group Android churn attempts by repeated guest tuple, without exporting network identifiers."""
from collections import Counter
import json
from pathlib import Path
import sys


RUNS = ("49613651033", "49616098409", "49616696144")
TRANSPORTS = ("vless-raw-reality-vision", "vless-websocket-tls", "vless-xhttp-h2-tls")
BOUNDARY_MS = 60_000
KEYS = ("attempts", "verified", "failures", "first_seen", "first_seen_failed", "rapid", "rapid_failed",
        "late", "late_failed", "after_failure", "overlap", "unknown", "unknown_failed", "missing_syn_evidence",
        "connect_timeouts", "failed_syn_packets", "failed_syn_retransmits", "failed_syn_ack_packets")


def success(row):
    return not row.get("error_stage") and "eof_ms" in row


def summarize(waves, observer):
    # Direct control (wave zero) has a different destination and source.
    # History must span VPN bursts, but never a different guest or transport.
    history, events, counts = {}, [], Counter(dict.fromkeys(KEYS, 0))
    coverage = (observer.get("coverage_errors") == [] and observer.get("socket_drops") == 0)
    traces = {w["series"]: w for w in observer.get("series", [])} if coverage else {}
    for wave in waves:
        if wave["series"] == 0:
            continue
        trace = traces.get(wave["series"], {})
        ports = trace.get("local_port_observations") or {}
        observations = {item["id"]: item for item in ports.get("connect_failures", [])}
        for row in sorted(wave["connections"], key=lambda r: r["start_ms"]):
            number, start = row["id"], row["start_ms"]
            value = row.get("local_port")
            known = type(value) is int and 0 < value <= 65535 and row.get("source_is_tun") is True
            prev = history.get(value) if known else None
            delta = start - prev["start_ms"] if prev else None
            gap = delta - prev["lifetime_ms"] if prev and type(prev.get("lifetime_ms")) is int else None
            if known:
                history[value] = row
            if not known or (prev and gap is None):
                kind = "unknown"
            elif prev is None:
                kind = "first_seen"
            elif gap < 0:
                kind = "overlap"
            else:
                kind = "rapid" if gap < BOUNDARY_MS else "late"
            failed = not success(row)
            counts["attempts"] += 1
            counts["failures" if failed else "verified"] += 1
            counts[kind] += 1
            if failed:
                counts[kind + "_failed"] += 1
            if prev and not success(prev):
                counts["after_failure"] += 1
            timed_out = row.get("error_stage") == "connect" and row.get("error_class") == "SocketTimeoutException"
            counts["connect_timeouts"] += timed_out
            item = observations.get(number)
            packets = replies = matched = None
            if (known and row.get("error_stage") == "connect" and item
                    and item.get("local_port") == value and item.get("source_is_tun") is True
                    and type(item.get("syn_packets")) is int and item["syn_packets"] > 0
                    and type(item.get("syn_ack_packets")) is int and item["syn_ack_packets"] >= 0):
                packets, replies = item["syn_packets"], item["syn_ack_packets"]
                matched = replies > 0
                counts["failed_syn_packets"] += packets
                counts["failed_syn_retransmits"] += packets - 1
                counts["failed_syn_ack_packets"] += replies
            elif (known and not failed and ports.get("unverified_connect_ids") == []
                  and trace.get("app_attempts") == len(wave["connections"])
                  and ports.get("connects_with_matching_guest_handshake") == len(wave["connections"]) - len(observations)):
                # Successful per-ID matches were checked by the observer, but
                # only failures have individual SYN and SYN-ACK packet counts.
                matched = True
            counts["missing_syn_evidence"] += matched is None
            if kind == "first_seen" and not failed:
                continue
            events.append(dict(series=wave["series"], previous_id=prev["id"] if prev else None, id=number,
                               previous_verified=success(prev) if prev else None, kind=kind,
                               start_ms=start, since_start_ms=delta, since_end_ms=gap,
                               lifetime_ms=row.get("lifetime_ms"), connected_ms=row.get("connected_ms"),
                               result="timeout" if timed_out else "failed" if failed else "verified",
                               syn_ack_seen=matched, syn_packets=packets, syn_ack_packets=replies,
                               first_syn_ms=item.get("first_syn_offset_ms") if item and packets else None,
                               last_syn_ms=item.get("last_syn_offset_ms") if item and packets else None))
    return counts, events


def report(root):
    results, missing, totals = [], [], Counter(dict.fromkeys(KEYS, 0))
    for run in RUNS:
        for transport in TRANSPORTS:
            folders = sorted((root / run / ("android-vless-" + transport)).glob("android-security-emulator.*/tcp-churn.json"))
            if not folders:
                missing.append(dict(run=run, transport=transport))
                continue
            path, = folders
            data = json.loads(path.read_text())
            waves = data["waves"]
            if (data["transport"] != transport or [w["series"] for w in waves] != list(range(4)) or
                    [x["id"] for w in waves for x in w["connections"]] != list(range(800))):
                raise ValueError(f"{run} {transport}: invalid guest receipt")
            trace = path.with_name("churn-guest-syn.json")
            counts, events = summarize(waves, json.loads(trace.read_text()) if trace.exists() else {})
            totals.update(counts)
            results.append(dict(run=run, transport=transport, counts=counts, events=events))
    return dict(boundary_ms=BOUNDARY_MS,
                method="VPN only. Consecutive attempts on the same guest tuple within each artifact. "
                       "Rapid means less than 60 s since prior application completion, not measured TCP state. "
                       "First seen is relative to observed sockets. Missing attributes stay unknown. "
                       "Times are guest elapsed milliseconds. SYN offsets are relative to the attempt. "
                       "Individual packet counts are available only for matched failures.",
                missing=missing, totals=totals, trials=results)


def self_test():
    def row(i, ms, active=True):
        return dict(id=i, start_ms=ms, lifetime_ms=400, eof_ms=399, local_port=58700, source_is_tun=active)
    waves = [dict(series=0, connections=[row(0, 0)]),
             dict(series=1, connections=[row(200, 500), row(201, 60_899), row(202, 121_299),
                                         row(203, 121_400), row(204, 122_000, False),
                                         dict(id=205, start_ms=123_000, error_stage="connect")])]
    c, events = summarize(waves, {})
    assert [c[k] for k in ("first_seen", "rapid", "rapid_failed", "late", "overlap", "unknown", "unknown_failed")] == [1, 1, 0, 1, 1, 2, 1]
    assert all(e["syn_ack_seen"] is None for e in events) and "58700" not in json.dumps(events)
    failure = dict(id=202, start_ms=12_000, lifetime_ms=8_000, source_is_tun=True, local_port=58700,
                   error_stage="connect", error_class="SocketTimeoutException")
    waves = [dict(series=1, connections=[row(200, 500), row(201, 2_000), failure])]
    observed = dict(id=202, source_is_tun=True, local_port=58700, syn_packets=7, syn_ack_packets=0)
    ports = dict(connects_with_matching_guest_handshake=2, unverified_connect_ids=[], connect_failures=[observed])
    trace = dict(socket_drops=0, coverage_errors=[], series=[dict(series=1, app_attempts=3, local_port_observations=ports)])
    c, events = summarize(waves, trace)
    assert c["rapid"] == 2 and c["rapid_failed"] == c["connect_timeouts"] == 1
    assert [e["syn_ack_seen"] for e in events] == [True, False] and c["failed_syn_retransmits"] == 6
    del observed["syn_ack_packets"]
    assert summarize(waves, trace)[1][-1]["syn_ack_seen"] is None


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif len(sys.argv) == 2:
        print(json.dumps(report(Path(sys.argv[1])), indent=2, allow_nan=False))
    else:
        sys.exit("usage: analyze_android.py ARTIFACT_ROOT | --self-test")
