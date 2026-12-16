"""Induce three controlled waits in the test receiver, outside tunnel workers."""
import ctypes
import os
import time

# Avoid five-second boundaries, TCP series, and periodic Go snapshots.
PULSES = ((17, 376), (67, 490), (137, 730))


def queue_sink_profile(report):
    return (report.get("ring_mode") == "queue" and report.get("sender_process") == "spawn"
            and report.get("udp_duration") == "checkpointabba-ipv6"
            and report.get("transport") == "udp-ipv6" and "reader_probe" not in report)


def valid_queue_sink(report):
    return (queue_sink_profile(report) and type(report.get("queue_sink_mib")) is int
            and report["queue_sink_mib"] == 8 and type(report.get("client_receive_capacity")) is int
            and report["client_receive_capacity"] == 8 * 1024**2)


def configure(report):
    size = os.getenv("FV_WINTUN_READER_MIB")
    sink = os.getenv("FV_WINTUN_QUEUE_SINK_MIB")
    if sink is not None:
        if sink != "8" or size is not None or not queue_sink_profile(report):
            raise ValueError("Queue sink control needs isolated IPv6 queue pressure without reader pauses")
        # Only the final UDP socket changes. Preserve the driver, FIFO and pulse schedule.
        report["queue_sink_mib"] = 8
        return None
    if size is None:
        return None
    if (size not in ("2", "8") or report.get("ring_mode") != "native"
            or report.get("sender_process") != "spawn"
            or report.get("udp_duration") != "checkpointabba-ipv6"):
        raise ValueError("Receiver probe needs an unperturbed private IPv6 adapter and independent sender")
    report["reader_probe"] = dict(capacity_mib=int(size), pauses=[], format_version=2)
    return report["reader_probe"]


def pending_reader(client):
    # FIONREAD on a connected Winsock datagram socket returns total queued
    # bytes. Never consume a datagram while measuring queue occupancy.
    api = ctypes.WinDLL("ws2_32")
    ioctl = api.ioctlsocket
    ioctl.argtypes = [ctypes.c_size_t, ctypes.c_long, ctypes.POINTER(ctypes.c_ulong)]
    ioctl.restype = ctypes.c_int
    value = ctypes.c_ulong()

    def pending():
        if ioctl(client.fileno(), 0x4004667F, ctypes.byref(value)) != 0:
            raise OSError(api.WSAGetLastError(), "FIONREAD")
        return value.value

    return pending


def check_pulse(probe, pending, start, now, rx, live):
    i = len(probe["pauses"])
    if i == len(PULSES) or now < start + PULSES[i][0]:
        return
    offset, delay = PULSES[i]
    sent = live.sent
    before = pending()
    begin = time.perf_counter()
    until = begin + delay / 1000
    while (remaining := until - time.perf_counter()) > 0:
        time.sleep(remaining)
    after = pending()
    end = time.perf_counter()
    probe["pauses"].append(dict(offset=offset, request_ms=delay, start_ms=(begin-start)*1000,
                                end_ms=(end-start)*1000, before_bytes=before, after_bytes=after,
                                last_read_id=rx.highest, verified=rx.received, sent_before=sent,
                                sent_after=live.sent))


def valid(report):
    probe = report.get("reader_probe", {})
    version = probe.get("format_version", 1)
    if type(version) is not int or version not in (1, 2):
        return False
    mib = probe.get("capacity_mib")
    if (type(mib) is not int or mib not in (2, 8)
            or report.get("client_receive_capacity") != mib * 1024**2
            or report.get("udp_duration") != "checkpointabba-ipv6"
            or report.get("ring_mode") != "native" or report.get("sender_process") != "spawn"
            or len(probe.get("pauses", [])) != len(PULSES)):
        return False
    previous = 0
    for (offset, ms), p in zip(PULSES, probe["pauses"]):
        if (p["offset"] != offset or p["request_ms"] != ms
                or not offset*1000 <= p["start_ms"] < offset*1000 + 500
                or not ms-0.001 <= p["end_ms"]-p["start_ms"] < 1000
                or not all(type(p[k]) is int and p[k] >= 0 for k in (
                    "before_bytes","after_bytes","verified","last_read_id","sent_before","sent_after"))
                or not previous < p["verified"] <= p["last_read_id"]+1 <= p["sent_before"]+1
                or not p["sent_before"] < p["sent_after"] <= report["udp"]["sent"]
                or not p["before_bytes"] < p["after_bytes"]
                # The older observer required an integral datagram count.
                # Winsock reports the exact byte ceiling at saturation.
                # Replay old failures unchanged. Never round up the count.
                or any(n % 1280 and (version == 1 or n != report["client_receive_capacity"])
                       for n in (p["before_bytes"], p["after_bytes"]))):
            return False
        previous = p["sent_after"]
    return True


def rows(report, run, runner):
    if "reader_probe" not in report:
        return []
    probe = report["reader_probe"]
    return [dict(run=run, runner=runner, capacity_mib=probe["capacity_mib"],
                 format_version=probe.get("format_version", 1),
                 at_capacity=row["after_bytes"] == report["client_receive_capacity"],
                 capacity_bytes=report["client_receive_capacity"], valid=valid(report), **row)
            for row in probe["pauses"]]
