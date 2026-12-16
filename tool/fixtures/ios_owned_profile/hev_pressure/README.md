# HEV UDP output pressure probe

The Darwin output adapter maps a refused `writev` (`EAGAIN` or `ENOBUFS`) to
`ERR_WOULDBLOCK`. The channels-wait build retries once. On two refusals the
session frees its packet and reports receive progress, even though no bytes
reached the writer. Thus a matched enqueue and pop count cannot prove delivery.

## Run locally on macOS

Use the verified source tree from [hev_channels_wait.py](../hev_channels_wait.py)
after [hev_channels.py](../hev_channels.py). The runner checks source digests
and requires a fresh output directory under this checkout's ignored `build/`.

```sh
python3 -B tool/fixtures/ios_owned_profile/hev_pressure/run.py \
    build/dec16-udp/hev-channels-wait/source build/pressure-host \
    --enable --check-iphoneos --repeat 5
```

With no flags the command runs the original control alone. `--enable` also
runs the generated tree with the feature disabled and enabled. The runner
checks that the first two CSVs match apart from wall time. `--repeat 5`
records five more executions of each binary in `repeat.csv` (795 rows).
`--check-iphoneos` requires Xcode and compiles both changed units for arm64.
It performs a relocatable link (`ld -r`) for all four flag combinations.
`link-checks.csv` lists the resulting pressure symbols. The mixed pairs
must expose an unresolved `fv_pressure_writer_active` or `fv_pressure_output`.
The matching pairs must resolve the pressure interface. Other HEV and lwIP
objects remain external. This check does not link or install an extension.

The host supplies a post-handshake session and two connected IPv4 loopback
UDP sockets. A native proof datagram starts every case before measurements.
The original C channel registry, HEV task scheduler, SOCKS parser,
`hev_socks5_session_udp_fwd_b`, lwIP `udp_sendfrom`, netif callbacks and Darwin
iovec assembly run in-process. The final `writev` is synthetic. Each complete
datagram is checked for its family, ports, payload and order. IPv4 and IPv6
refer to the inner packet. No TUN, VPN, device or remote service is opened.

## Bound and scope

For a separate clean **test-only** source copy without host objects use

```sh
python3 -B tool/fixtures/ios_owned_profile/hev_pressure/prepare.py \
    build/dec16-udp/hev-channels-wait/source build/pressure-ios --enable
```

Only `-DFV_HEV_PRESSURE=1` on both translation units enables the change.
The eligible path requires the iOS channels build (or its host test),
UDP-in-UDP association and a live RX token. This covers native heads and
socket fallback while a token remains registered. Unregistered sessions
keep the old path. The probe does not modify the SDK or vendored sources.

* The same HEV task retains its original packet reference. The existing
  lwIP lock covers each send. Neither that lock nor the channel registry
  lock is held across a retry sleep. A busy retry lock costs one turn.
* Only one wholly refused write plus `ERR_WOULDBLOCK` qualifies for a
  retry. Full or partial acceptance, multiple writes with an error,
  cancellation and hard failures never trigger a replay. A second HEV task
  exercises termination, token retirement and temporary mutex contention.
* At most four 1 ms sleeps and four additional sends are allowed per
  datagram. The 8 ms admission deadline starts at the first qualifying
  refusal. The initial mutex wait, scheduler latency, preemption and time
  inside the OS can extend wall time. There is no queue-wide latency bound.
* The `real` case uses the monotonic clock. The other cases use a scripted
  clock alongside real HEV sleeps so that the retry limit and exact
  deadline can be exercised independently of host scheduling. `wall_ms`
  always measures real elapsed time while draining the offered packets.

## How to read the CSVs

`control.csv`, `disabled.csv` and `retry.csv` contain 53 cases each. The
original 29 cases remain, with 20 prefix-only cases, two EBADF cases and
two IPv4 fragment failures added. `last_fwd_rc` records the HEV forwarding
return value for the last datagram. A value of 1 indicates receive progress,
and -1 terminates the association. Check `accepted` for actual complete writes.

The `short0_*` through `short4_*` cases return zero through four bytes
of the Darwin address-family prefix with stale `EAGAIN` or `EIO`.
On the control, stale `EAGAIN` leads to a second write and stale `EIO`
terminates the association. On the candidate, every nonnegative prefix-only
write is recorded once as an ambiguous loss, without replay or termination.
The writer normalizes the prefix-only status only during the observed send.
True negative `EIO` and `EBADF` writes remain fatal, including on the
second IPv4 fragment where this lwIP fragmenter ignores the netif error.

Under two or four successive refusals the enabled candidate accepts one complete
datagram, compared with zero for the control. The mixed ten-packet burst
repeats refusal counts 0, 1, 2, 4 and 5 twice. It accepts 8/10 versus 4/10.
Under sustained refusal all 32 queued packets still fail, and the candidate
requests 128 sleeps versus 32. This cost can increase queueing at high load.
Partial delivery in the transient fragment test also counts as a loss.
These synthetic outcomes do not establish the failure rate, speed, CPU or
root cause on a physical iPhone.

`fv_hev_pressure_stat(unsigned int index)` returns a process-wide atomic
64-bit count, or `UINT64_MAX` for an invalid index. The `fv_*` columns
in `retry.csv` follow index order 0 through 12 and contain case deltas.
After all sends settle, `offered = accepted + dropped` and
`dropped = exhausted + expired + cancelled + hard + ambiguous`.
`blocked` counts retry-eligible denials, `sleeps` counts requested waits,
`retries` counts actual extra calls to lwIP, `recovered` counts accepted
datagrams after pressure and `lock_busy` counts skipped turns. The native
unregistered control is deliberately outside this accounting. The counters
start after successful parsing and packet allocation. They exclude earlier
losses, and writer acceptance cannot prove receipt by a downstream peer.
