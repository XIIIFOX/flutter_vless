"""Optional separate interpreter for hosted Wintun ABBA and SWEEP measurements.

The child borrows one qualified relay socket. The parent owns the control
connection, receiver, sampling and all worker lifetimes. No per-packet pipe
messages or reconstructed timestamps are used.
"""
from contextlib import contextmanager, ExitStack
import math
import multiprocessing as mp
from multiprocessing.shared_memory import SharedMemory
import os
import socket
import time

import runtime_smoke as smoke
import runtime_udp_phase as phase

FLAG = "FV_WINTUN_ISOLATE_SENDER"


class Layout:
    """One bounded shared allocation. No payloads or per-sample snapshots."""

    def __init__(self, mode):
        if mode not in (phase.ABBA, phase.SWEEP):
            raise ValueError("Invalid isolated sender phase")
        self.mode = mode
        self.seconds = phase.LENGTH[mode]
        self.packets = self.seconds * phase.RATE
        self.groups = self.packets // phase.BURST
        # Published starts, published returns, final sender clock, then both arrays.
        self.size = (3 + self.groups + self.packets) * 8


def requested(profile):
    flag = os.getenv(FLAG, "0")
    if flag not in ("0", "1") or (flag == "1" and profile not in phase.MODES):
        raise ValueError("Isolated sender requires a dedicated IPv6 ABBA or SWEEP profile")
    return flag == "1"


class Association(smoke.IPv6PayloadState):
    """Fail closed on any loss or replacement of the one SOCKS association."""

    def __init__(self):
        super().__init__()
        self.revoked = mp.get_context("spawn").Semaphore(0)
        self.invalid = False
        self.qualified = None

    def revoke(self):
        self.invalid = True
        self.revoked.release()

    def control_open(self, sock, source):
        with self.lock:
            if self.closed or self.invalid or self.controls:
                self.revoke()
                return False
            self.controls[sock] = source
            return True

    def control_close(self, sock):
        self.revoke()
        super().control_close(sock)

    def close(self):
        self.revoke()
        super().close()

    def accept(self, *args, **kwargs):
        # The dedicated origin reads data directly from the UDP socket.
        # This callback is used by Socks only for unexpected control data.
        self.revoke()
        return super().accept(*args, **kwargs)

    def qualify(self, relay, peer):
        # Called only after the owned nonce challenge was returned intact.
        with self.lock:
            if self.qualified is not None or not 0 < peer[1] <= 65535:
                raise AssertionError("Unexpected second UDP qualification")
            self.qualified = relay, relay.getsockname(), peer

    def validate(self, relay, peer):
        local = relay.getsockname()
        with self.lock:
            if (self.closed or self.errors or self.invalid or list(self.controls.values()) != [local[0]]
                    or next(iter(self.controls)).getsockname() != local
                    or self.qualified != (relay, local, peer)):
                raise AssertionError("Expected the original SOCKS control socket and qualified UDP peer")


class Prefix:
    """One writer. A reader can see only entries already published under the lock."""

    def __init__(self, words, lock, index, begin, capacity):
        self.words, self.lock, self.index = words, lock, index
        self.begin, self.capacity = begin, capacity

    def append(self, value):
        n = int(self.words[self.index])
        if n >= self.capacity:
            raise OverflowError("Sender trace exhausted")
        self.words[self.begin+n] = value
        publish(self.words, self.lock, self.index, n+1)

    def __len__(self):
        return int(read(self.words, self.lock, self.index))

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError("Unpublished sender timestamp")
        return self.words[self.begin+index]

    def view(self):
        # Only after the writer exits. A view is capped at the published
        # count, including an incomplete final group on failed transfers.
        return self.words[self.begin:self.begin+len(self)].toreadonly()


def publish(words, lock, index, value):
    if not lock.acquire(timeout=1):
        raise TimeoutError("Sender publication stalled")
    try:
        words[index] = value
    finally:
        lock.release()


def read(words, lock, index):
    if not lock.acquire(timeout=1):
        raise TimeoutError("Sender clock stalled")
    try:
        return words[index]
    finally:
        lock.release()


class Clock:
    def __init__(self, words, lock, layout):
        if words.nbytes < layout.size:
            raise ValueError("Truncated shared sender clock")
        self.words, self.lock, self.layout = words, lock, layout
        self.began = Prefix(words, lock, 0, 3, layout.groups)
        self.completed = Prefix(words, lock, 1, 3+layout.groups, layout.packets)

    @property
    def sent(self):
        return len(self.completed)

    @property
    def end(self):
        return read(self.words, self.lock, 2) or None


class ChildEndpoint:
    def __init__(self, relay, local, peer, header, revoked):
        if (relay.family != socket.AF_INET or relay.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_DGRAM
                or relay.getsockname() != local or peer[0] != local[0] or not 0 < peer[1] <= 65535):
            raise AssertionError("Unexpected shared relay")
        relay.setblocking(False)
        self.relay, self.peer, self._header, self.revoked = relay, peer, header, revoked

    def header(self):
        return self._header

    def verify_peer(self, peer):
        if peer != self.peer or self.revoked.acquire(False):
            raise AssertionError("Lost the qualified relay association")


class Cancellation:
    def __init__(self, pipe):
        self.pipe = pipe

    def is_set(self):
        # After START, the parent can only cancel. EOF also stops the sender.
        return self.pipe.poll()


def handles():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        value = wintypes.DWORD()
        if not ctypes.windll.kernel32.GetProcessHandleCount(wintypes.HANDLE(-1), ctypes.byref(value)):
            raise ctypes.WinError()
        return value.value
    # The local spawn test on macOS uses the same accounting on descriptors.
    return len(os.listdir("/dev/fd"))


def _send(pipe, shm, lock, relay, local, peer, header, nonce, revoked, mode):
    from runtime_udp_downlink import Sender
    from runtime_udp_sustained import duration

    with pipe:
        try:
            with ExitStack() as stack:
                stack.callback(shm.close)
                if os.name == "nt":
                    relay = socket.fromshare(pipe.recv_bytes())
                stack.enter_context(relay)
                words = stack.enter_context(shm.buf.cast("d"))
                endpoint = ChildEndpoint(relay, local, peer, header, revoked)
                layout = Layout(mode)
                clock = Clock(words, lock, layout)
                sender = Sender(trace=True, phase_arm=layout.mode)
                sender.began, sender.completed = clock.began, clock.completed
                sender.cancel = Cancellation(pipe)
                before = handles()
                with duration(layout.seconds):
                    pipe.send("READY")
                    if not pipe.poll(15):
                        return
                    start = pipe.recv()
                    if start is None:
                        return
                    cpu = time.process_time()
                    sender.run(start, endpoint, peer, nonce)
                    cpu = time.process_time() - cpu
                    publish(words, lock, 2, sender.end)
            # The pipe carries only small metadata and recorded gap details.
            # The interval timestamps remain in shared memory through join.
            pipe.send(dict(sent=sender.sent, error=sender.error, waits=sender.waits, gaps=sender.gaps,
                           socket_closed=relay.fileno() == -1, handles_before=before, handles_after=handles(),
                           cpu_s=cpu, start=start))
        except Exception as error:
            # Never include the endpoint, nonce or shared socket information.
            try:
                pipe.send(type(error).__name__)
            except (OSError, EOFError):
                pass


class Live(Clock):
    def __init__(self, words, lock, pipe, worker, layout, stack):
        super().__init__(words, lock, layout)
        self.pipe, self.worker, self.stack = pipe, worker, stack
        self.receipt = {}

    def start(self, epoch):
        self.epoch = epoch
        self.pipe.send(epoch)

    def check_running(self):
        if not self.worker.is_alive() and self.end is None:
            raise RuntimeError("Isolated sender stopped before publishing an end time")

    def finish(self, sender):
        if self.end is None:
            self.check_running()
            self.pipe.send(None)
        # Read before join. A long pause list can exceed the pipe capacity.
        if not self.pipe.poll(2):
            raise TimeoutError("Isolated sender did not finish")
        result = self.pipe.recv()
        self.worker.join(2)
        if self.worker.exitcode != 0 or not isinstance(result, dict):
            raise RuntimeError("Isolated sender failed")
        # Keep both views alive only through summary generation. Copying the
        # full SWEEP trace here would allocate another 126.56 MiB.
        sender.began = self.stack.enter_context(self.began.view())
        sender.completed = self.stack.enter_context(self.completed.view())
        sender.end, sender.sent = self.end, result.pop("sent")
        if (result.pop("start") != self.epoch or sender.end is None or sender.end < self.epoch
                or len(sender.completed) != sender.sent
                or not sender.sent <= len(sender.began) * phase.BURST <= sender.sent + phase.BURST):
            raise ValueError("Inconsistent sender clock or prefix")
        sender.waits, sender.error, sender.gaps = result.pop("waits"), result.pop("error"), result.pop("gaps")
        for i, stamp in enumerate(sender.began):
            first = i*phase.BURST
            previous = sender.completed[first-1] if first else self.epoch
            following = sender.completed[first] if first < sender.sent else sender.end
            if not previous <= stamp <= following:
                raise ValueError("Invalid group clock")
        if sender.completed and sender.completed[-1] > sender.end:
            raise ValueError("Invalid completion clock")
        self.receipt.update(result, joined=True, shared_bytes=self.layout.size, group_count=len(sender.began),
                            completion_count=len(sender.completed), end_ms=(sender.end-self.epoch)*1000)


@contextmanager
def session(endpoint, peer, nonce, mode=phase.ABBA):
    """Create the interpreter and socket before starting any transfer clocks."""
    from runtime_udp_downlink import COUNT, SECONDS, PORT

    layout = Layout(mode)
    local = endpoint.relay.getsockname()
    if (SECONDS != layout.seconds or COUNT != layout.packets or len(nonce) != 16
            or endpoint.target != smoke.IPV6_PAYLOAD_TARGET or PORT != smoke.IPV6_PAYLOAD_PORT
            or endpoint.address != local[0] or not isinstance(endpoint.control, Association)):
        raise ValueError("Isolated sender outside the admitted measurement")
    endpoint.verify_peer(peer)
    endpoint.control.validate(endpoint.relay, peer)
    ctx = mp.get_context("spawn")
    before = handles()
    with ExitStack() as stack:
        shm = SharedMemory(create=True, size=layout.size)
        stack.callback(shm.unlink)
        stack.callback(shm.close)
        words = stack.enter_context(shm.buf.cast("d"))
        lock = ctx.Lock()
        parent, child = ctx.Pipe()
        stack.enter_context(parent)
        stack.enter_context(child)
        # Windows shares directly with this child's PID, without a persistent
        # resource-sharer listener. POSIX spawn duplicates the descriptor.
        relay = None if os.name == "nt" else endpoint.relay
        worker = ctx.Process(target=_send, args=(child, shm, lock, relay, local, peer, endpoint.header(),
                                                 nonce, endpoint.control.revoked, mode), daemon=True)
        worker.start()
        child.close()
        try:
            if os.name == "nt":
                parent.send_bytes(endpoint.relay.share(worker.pid))
            if not parent.poll(15) or parent.recv() != "READY":
                raise RuntimeError("Isolated sender did not start")
            endpoint.verify_peer(peer)
            endpoint.control.validate(endpoint.relay, peer)
            live = Live(words, lock, parent, worker, layout, stack)
            yield live
        finally:
            if worker.is_alive():
                parent.close()
                worker.join(2)
                if worker.is_alive():
                    worker.terminate()
                    worker.join(5)
            worker.close()
    # Release the last semaphore references before counting handles again.
    live.lock = live.began.lock = live.completed.lock = None
    del lock
    live.receipt.update(channels_closed=child.closed and parent.closed, parent_handles_before=before,
                        parent_handles_after=handles(), resources_closed=shm.buf is None)


def valid(report):
    """A missing or mismatched process receipt may never qualify the run."""
    u = report["udp"]
    probe = u.get("sender_probe", {})
    data = probe.get("spawn", {})
    timer = probe.get("independent_timer", {})
    mode = phase.MODES.get(report.get("udp_duration"))
    if not (report.get("sender_process") == "spawn" and mode in phase.LENGTH
            and report.get("phase_arm") == mode and u["checks"].get("timer_coverage") is True
            and probe.get("mode") == "send-first" and isinstance(data, dict)
            and timer.get("covered") is True and type(timer.get("last_ms")) in (float, int)
            and math.isfinite(timer["last_ms"])):
        return False
    layout = Layout(mode)
    # The first ABBA pair predates the shared allocation field. The hourly
    # profiles have always required the exact capacity in their receipt.
    if mode == phase.SWEEP or "shared_bytes" in data:
        if type(data.get("shared_bytes")) is not int or data["shared_bytes"] != layout.size:
            return False
    return (report.get("load_minutes") == layout.seconds // 60
            and all(data.get(k) is True for k in ("joined", "socket_closed", "channels_closed", "resources_closed"))
            and all(type(data.get(k)) is int and data[k] > 0 for k in
                    ("handles_before", "handles_after", "parent_handles_before", "parent_handles_after"))
            and type(data.get("group_count")) is int and data["group_count"] == layout.groups
            and type(data.get("completion_count")) is int and data["completion_count"] == u["sent"] == layout.packets
            and all(type(data.get(k)) in (int, float) and math.isfinite(data[k]) for k in ("cpu_s", "end_ms"))
            and data["cpu_s"] >= 0 and phase.deadline(layout.packets-phase.BURST, mode)*1000 <= data["end_ms"]
            <= u["measured_s"]*1000 <= timer["last_ms"] + 1e-6)
