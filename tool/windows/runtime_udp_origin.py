"""An opt-in UDP receive request on the single owned Xray SOCKS relay."""
import ipaddress
import socket
import time


CAPACITY = 512 * 1024
# Xray infra/conf/transport_sockopt.go takes strings, including decimal option IDs.
OPTION = dict(system="windows", network="udp", level="65535", opt="4098",
              type="int", value=str(CAPACITY))


def capability():
    """Only prove that Winsock accepts this size on an independent IPv4 UDP socket."""
    if (socket.SOL_SOCKET, socket.SO_RCVBUF) != (65535, 4098):
        raise RuntimeError("Unexpected Winsock constants")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        original = control.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        control.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, CAPACITY)
        actual = control.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
    if not 0 < original < CAPACITY or actual != CAPACITY:
        raise AssertionError("Isolated Winsock capacity control failed")
    return dict(before=original, after=actual)


def configure(config, endpoint, arm, report):
    # The outer SOCKS relay uses the owned IPv4 underlay for both inner families.
    target, = [out for out in config["outbounds"] if out.get("tag") == "udp-origin"]
    host, port = endpoint.relay.getsockname()
    if (arm not in ("A", "B") or host != endpoint.address or target != {
            "tag": "udp-origin", "protocol": "socks",
            "settings": {"servers": [{"address": host, "port": port}]}}):
        raise AssertionError("Expected the dedicated local SOCKS UDP peer")
    if arm == "B":
        target["streamSettings"] = {"sockopt": {"customSockopt": [OPTION.copy()]}}
    report["origin_socket"] = dict(tag="udp-origin", protocol="socks", outer_family=4,
        requested=CAPACITY if arm == "B" else None, xray_readback=None,
        standalone_winsock_control=capability())


def witness(report, endpoint, peer, worker, stage):
    """Match the SOCKS challenge source to the owned Xray UDP endpoint, without logging addresses."""
    endpoint.verify_peer(peer)
    local = ipaddress.ip_address(peer[0])
    def matches(addr):
        ip = ipaddress.ip_address(addr.ip)
        return addr.port == peer[1] and (ip.is_unspecified or ip == local or getattr(ip, "ipv4_mapped", None) == local)
    report["origin_socket"][stage] = (worker.is_running() and any(
        c.laddr and matches(c.laddr) for c in worker.net_connections(kind="udp")))


def cpu_diagnostics(rows, windows, roles):
    # Keep the original pass/fail denominator. QPC checks wall-clock alignment
    # only. User and kernel seconds still come from the same process counter.
    for a, b, window in zip(rows, rows[1:], windows):
        dt = b["qpc_s"] - a["qpc_s"]
        if dt <= 0:
            raise AssertionError("Non-increasing QPC")
        window["qpc_seconds"] = dt
        for role in roles:
            worker = window["workers"][role]
            for field in ("user_seconds", "kernel_seconds"):
                worker[field] = b["processes"][role][field] - a["processes"][role][field]
            worker["qpc_cpu_pct"] = worker["cpu_seconds"] * 100 / dt
            worker["cycles_per_verified"] = worker["cycles"] / window["verified"] if window["verified"] else None
        window["qpc_cpu_pct"] = sum(x["qpc_cpu_pct"] for x in window["workers"].values())
    peak = max(windows, key=lambda x: x["cpu_pct"])
    return dict(process_clock="psutil user + kernel", gate_clock=time.get_clock_info("monotonic").implementation,
                check_clock=time.get_clock_info("perf_counter").implementation,
                peak_end_s=peak["end_s"], qpc_peak_pct=max(w["qpc_cpu_pct"] for w in windows),
                peak_workers=peak["workers"], intervals_at_or_above_50=sum(w["cpu_pct"] >= 50 for w in windows),
                incomplete_windows=sum(any(x["cpu_seconds"] <= 0 for x in w["workers"].values()) for w in windows))
