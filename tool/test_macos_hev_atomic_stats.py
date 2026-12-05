#!/usr/bin/env python3
"""Check the exact HEV counter operations without running a tunnel."""
import argparse
import os
from pathlib import Path
import re
import subprocess


def here(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def generated_operations(source):
    text = source.read_text()
    declarations = re.findall(r"^static (?:_Atomic )?size_t stat_(?:tx|rx)_(?:packets|bytes);$", text, re.M)
    assert len(declarations) == 4, "Expected exactly the four production statistics"
    helper = ""
    if "hev_stats_add (" in text:
        helper_start = "static inline void\nhev_stats_add ("
        helper = helper_start + here(text, helper_start, "\n}\n") + "\n}\n"

    def operations(part, count):
        rows = [line.strip() for line in part.splitlines() if "stat_" in line]
        assert len(rows) == count, rows
        return "\n".join(rows)

    rx = operations(here(text, "netif_output_handler (", "    return ERR_OK;"), 2)
    tx = operations(here(text, "lwip_io_task_entry (", "        hev_task_mutex_lock"), 2)
    reset = operations(here(text, "void\nhev_socks5_tunnel_fini (", "\n}\n"), 4)
    getter_start = "void\nhev_socks5_tunnel_stats ("
    getter = getter_start + here(text, getter_start, "\n}\n") + "\n}\n"
    declarations = "\n".join(declarations)
    return f"""#include <stddef.h>
#include <stdatomic.h>
#define LOG_D(...) ((void)0)
{declarations}
{helper}
void fixture_rx(size_t s) {{
{rx}
}}
void fixture_tx(size_t length) {{
    struct {{ size_t tot_len; }} data = {{length}}, *buf = &data;
{tx}
}}
void fixture_reset(void) {{
{reset}
}}
{getter}
"""


HARNESS = r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sched.h>

void fixture_tx(size_t bytes);
void fixture_rx(size_t bytes);
void fixture_reset(void);
void hev_socks5_tunnel_stats(size_t *, size_t *, size_t *, size_t *);

enum { rounds = 200000 };
static atomic_uint readers_ready;
static atomic_bool writer_done;

static void *writer(void *unused) {
    (void)unused;
    while (atomic_load_explicit(&readers_ready, memory_order_acquire) != FIXTURE_READERS) sched_yield();
    for (size_t i = 0; i < rounds; ++i) {
        fixture_tx(17);
        if (i % 2 == 0) fixture_rx(41);
    }
    atomic_store_explicit(&writer_done, true, memory_order_release);
    return NULL;
}

static void *reader(void *unused) {
    (void)unused;
    size_t tx = 0, tx_bytes = 0, rx = 0, rx_bytes = 0;
    atomic_fetch_add_explicit(&readers_ready, 1, memory_order_release);
    do {
        size_t next_tx, next_tx_bytes, next_rx, next_rx_bytes;
        hev_socks5_tunnel_stats(&next_tx, &next_tx_bytes, &next_rx, &next_rx_bytes);
        assert(next_tx >= tx && next_tx_bytes >= tx_bytes && next_rx >= rx && next_rx_bytes >= rx_bytes);
        assert(next_tx <= rounds && next_tx_bytes <= rounds * 17);
        assert(next_rx <= rounds / 2 && next_rx_bytes <= rounds / 2 * 41);
        tx = next_tx;
        tx_bytes = next_tx_bytes;
        rx = next_rx;
        rx_bytes = next_rx_bytes;
    } while (!atomic_load_explicit(&writer_done, memory_order_acquire));
    return NULL;
}

int main(void) {
    fixture_reset();
    pthread_t writer_thread, reader_threads[FIXTURE_READERS];
    assert(pthread_create(&writer_thread, NULL, writer, NULL) == 0);
    for (unsigned int i = 0; i < FIXTURE_READERS; i++)
        assert(pthread_create(&reader_threads[i], NULL, reader, NULL) == 0);
    assert(pthread_join(writer_thread, NULL) == 0);
    for (unsigned int i = 0; i < FIXTURE_READERS; i++)
        assert(pthread_join(reader_threads[i], NULL) == 0);
    printf("Completed %d concurrent statistics reader(s)\n", FIXTURE_READERS);

    size_t tx, tx_bytes, rx, rx_bytes;
    hev_socks5_tunnel_stats(&tx, &tx_bytes, &rx, &rx_bytes);
    assert(tx == rounds && tx_bytes == rounds * 17 && rx == rounds / 2 && rx_bytes == rounds / 2 * 41);
    printf("Final tx_packets=%zu tx_bytes=%zu rx_packets=%zu rx_bytes=%zu\n", tx, tx_bytes, rx, rx_bytes);
    hev_socks5_tunnel_stats(NULL, NULL, NULL, &rx_bytes);
    assert(rx_bytes == rounds / 2 * 41);
    fixture_reset();
    hev_socks5_tunnel_stats(&tx, &tx_bytes, &rx, &rx_bytes);
    assert(tx == 0 && tx_bytes == 0 && rx == 0 && rx_bytes == 0);
    puts("PASS independent counters and reset after writer stop");
    return 0;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="HEV hev-socks5-tunnel.c")
    parser.add_argument("--output", type=Path, required=True, help="New directory for compiler and sanitizer output")
    parser.add_argument("--expect-race", action="store_true", help="Run the original plain counter process as a negative control")
    parser.add_argument("--readers", type=int, choices=range(1, 17), default=1)
    args = parser.parse_args()
    args.output.mkdir()
    operations = args.output / "operations.c"
    operations.write_text(generated_operations(args.source))
    harness = args.output / "concurrent-test.c"
    harness.write_text(HARNESS)
    exe = args.output / "concurrent-test"
    subprocess.run(["xcrun", "clang", "-O1", "-g", "-fsanitize=thread", "-pthread", f"-DFIXTURE_READERS={args.readers}", str(operations), str(harness),
                    "-o", str(exe)], check=True)
    env = dict(os.environ, TSAN_OPTIONS="halt_on_error=1:exitcode=66")
    result = subprocess.run([str(exe.resolve())], capture_output=True, text=True, env=env, timeout=30)
    (args.output / "tsan.log").write_text(result.stdout + result.stderr)
    race = "WARNING: ThreadSanitizer: data race" in result.stderr
    if args.expect_race:
        if result.returncode == 0 or not race:
            raise SystemExit("TSan did not verify the negative control. See tsan.log")
        print("PASS original counter read/write race reproduced")
    else:
        if result.returncode != 0 or race:
            raise SystemExit("The patched counter test did not pass under TSan. See tsan.log")
        print(result.stdout.strip())


if __name__ == "__main__":
    main()
