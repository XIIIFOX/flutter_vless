"""Diagnostic-only timer for the hosted Wintun sender.

A second interpreter sleeps independently of the sender/receiver GIL. Both
read the same performance counter (Windows Python >= 3.10). A simultaneous
late wake shows that *another process* was late too. It does not identify
the cause or excuse a missed deadline.
"""
from contextlib import contextmanager
import multiprocessing
import time

PERIOD = 0.010


def _watch(pipe):
    with pipe:
        begin = previous = time.perf_counter()
        cpu = time.process_time()
        pipe.send("READY")
        gaps = []
        ticks = 0
        while True:
            time.sleep(PERIOD)
            stop = pipe.poll()
            now = time.perf_counter()
            ticks += 1
            if now - previous >= 2 * PERIOD:
                # The requested sleep is not part of the overrun.
                gaps.append((previous + PERIOD, now))
            previous = now
            if stop:
                break
        if pipe.recv() == "STOP":
            pipe.send((begin, previous, ticks, time.process_time() - cpu, gaps))


def summarize(trace, start, end):
    begin, last, ticks, cpu, gaps = trace
    overrun = [dict(due_ms=(due - start) * 1000, resumed_ms=(now - start) * 1000)
               for due, now in gaps if due < end and start < now]
    return dict(period_ms=PERIOD * 1000, minimum_lateness_ms=PERIOD * 1000,
                covered=begin <= start <= end <= last and ticks > 0,
                first_ms=(begin - start) * 1000, last_ms=(last - start) * 1000,
                ticks=ticks, process_cpu_s=cpu, overruns=overrun)


@contextmanager
def observe():
    # Spawn before starting the UDP clock. No per-packet IPC. Terminate
    # only our own diagnostic child if setup or the live trial fails.
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    worker = ctx.Process(target=_watch, args=(child,), daemon=True)
    with parent, child:
        worker.start()
        child.close()
        try:
            if not parent.poll(15) or parent.recv() != "READY":
                raise RuntimeError("Independent timer did not start")

            def finish(start, end):
                parent.send("STOP")
                if not parent.poll(5):
                    raise TimeoutError("Independent timer did not stop")
                data = parent.recv()
                worker.join(5)
                if worker.exitcode != 0:
                    raise RuntimeError("Independent timer failed")
                return summarize(data, start, end)

            yield finish
        finally:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
            worker.close()
