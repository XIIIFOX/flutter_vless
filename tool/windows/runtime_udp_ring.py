"""Diagnostic-only Wintun pressure overlay. Never deployed with the runtime."""
from pathlib import Path
import os

MODES = ("drop", "queue", "native")
FIELDS = ("overflows", "queued", "drained", "dropped", "errors", "pending", "peak_packets",
          "peak_bytes", "max_age_us", "cancelled", "expired", "rejected", "direct_errors")


def requested():
    value = os.getenv("FV_WINTUN_RING", "")
    if not value:
        return None
    if (value not in MODES or os.getenv("UDP_DURATION") not in
            (("checkpointabba-ipv6", "checkpoint60sweep-ipv6") if value == "native"
             else ("checkpointabba-ipv6",)) or os.getenv("FV_WINTUN_ISOLATE_SENDER") != "1"):
        raise ValueError("Ring probe requires an isolated checkpoint sender")
    return value


# Only the pinned diagnostic overlay calls this, after checking input hashes.
def instrument(generated, mode):
    from runtime_udp_checkpoint import once
    if mode not in MODES:
        raise ValueError("Unrecognised ring mode")
    prefix = "internal/fixturewintun/"
    key = prefix + "tun_windows.go"
    driver = generated[key]
    driver = once(driver, "type NativeTun struct {", "type NativeTun struct {\n\tring ringExperiment")
    driver = once(driver, "return tun, nil", "tun.ring.send = tun.tryFrame\n\tbuffer.ObserveRing = tun.ring.report\n\treturn tun, nil")
    driver = once(driver, "tun.running.Wait()", "tun.running.Wait()\n\t\ttun.ring.spill.close()")
    driver = once(driver, """packet, err := tun.session.AllocateSendPacket(packetSize)
		switch err {
		case nil:
			// TODO: Explore options to eliminate this copy.
			copy(packet, buf[offset:])
			tun.session.SendPacket(packet)""", """err := tun.writeFrame(buf[offset:])
		switch err {
		case nil:""")
    generated[key] = once(driver, "case windows.ERROR_BUFFER_OVERFLOW:", "case errRingFull:")
    key = "buffer/fixture_checkpoint_windows.go"
    helper = once(generated[key], "type checkpointReport struct {",
                  'type checkpointReport struct {\n\tRing any `json:"ring"`')
    # Never invoke the queue while holding the marker lock.
    generated[key] = once(helper, "body, err := json.Marshal(probe.snapshot(uint32(sent)))",
                          """out := probe.snapshot(uint32(sent))
		out.Ring = ObserveRing()
		body, err := json.Marshal(out)""") + """
var ObserveRing func() any

func RingTrigger(ip []byte, next uint32) bool {
    ids := [...]uint32{15*4096, 40*4096, 120*4096}
    if next >= uint32(len(ids)) || len(ip) != 48+probeSize || ip[0]>>4 != 6 || ip[6] != 17 ||
        binary.BigEndian.Uint32(ip[48:]) != ids[next] || binary.BigEndian.Uint16(ip[40:]) != probeOrigin.Port() ||
        netip.AddrFrom16([16]byte(ip[8:24])) != probeOrigin.Addr() { return false }
    client := netip.AddrPortFrom(netip.AddrFrom16([16]byte(ip[24:40])), binary.BigEndian.Uint16(ip[42:]))
    probe.mu.Lock()
    defer probe.mu.Unlock()
    return probe.client.IsValid() && probe.client == client && probe.data.Tun.Calibrated &&
        fixtureBody(ip[48:]) && bytes.Equal(ip[52:68], probe.marker[:]) && udpChecksumOK(ip)
}
"""
    for name in ("udp_ring_queue.go", "udp_ring_probe_windows.go"):
        text = Path(__file__).with_name(name + ".in").read_text(encoding="utf-8")
        generated[prefix + name] = once(text, "RING_MODE", mode) if "probe" in name else text


def complete_pressure(record):
    """Elapsed time to the next allocation attempt, before the driver reply."""
    return (record["pulses"] == 3 and record["injected"] >= 3
            and all(376000 <= n < 1000000 for n in record["recovery_us"]))


def validate(record, mode):
    if (mode not in MODES or not isinstance(record, dict)
            or set(record) != {"mode", "injected", "actual", "pulses", "queue", "recovery_us"}
            or not isinstance(record["recovery_us"], list) or len(record["recovery_us"]) != 3
            or record["mode"] != mode or not isinstance(record["queue"], dict)
            or set(record["queue"]) != set(FIELDS)):
        raise ValueError("Invalid Wintun experiment receipt")
    q = record["queue"]
    counters = [record[k] for k in ("pulses", "injected", "actual")] + list(q.values()) + record["recovery_us"]
    if not all(type(v) is int and v >= 0 for v in counters):
        raise ValueError("Invalid Wintun experiment counters")
    if mode == "drop":
        if any(q.values()):
            raise ValueError("Unqueued control used the queue")
        return False
    if (q["overflows"] != record["actual"] + record["injected"]
            or q["direct_errors"] > q["errors"]
            or q["dropped"] != q["rejected"] + q["cancelled"] + q["expired"] + q["errors"]
            or q["queued"] != q["drained"] + q["pending"] + q["cancelled"] + q["expired"]
            + q["errors"] - q["direct_errors"]
            or not q["pending"] <= q["peak_packets"] <= min(4096, q["queued"])
            or q["peak_bytes"] > 4 * 1024 * 1024 or bool(q["queued"]) != bool(q["overflows"])
            or bool(q["queued"]) != bool(q["peak_packets"]) or bool(q["queued"]) != bool(q["peak_bytes"])):
        raise ValueError("Inconsistent Wintun queue receipt")
    if mode == "native" and (record["injected"] or record["pulses"] or any(record["recovery_us"])):
        raise ValueError("Synthetic event in an unperturbed trial")
    pressure = (complete_pressure(record) and q["drained"] >= 3
                and q["peak_bytes"] >= 1280 + 48 and q["max_age_us"] > 0)
    return (mode == "native" or pressure) and not (q["dropped"] or q["pending"] or q["max_age_us"] >= 1000000)
