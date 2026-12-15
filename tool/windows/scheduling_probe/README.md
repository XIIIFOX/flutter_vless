# Windows scheduling probe

This diagnostic cross-checks CPU accounting for the two continuously busy UDP test
processes on a disposable, administrator-level x64 Windows runner with up to 64
logical processors. The [system tracing provider](https://learn.microsoft.com/en-us/windows/win32/etw/configuring-and-starting-a-systemtraceprovider-session)
and [TraceEvent 4.0.2](https://www.nuget.org/packages/Microsoft.Diagnostics.Tracing.TraceEvent/4.0.2)
supply [context switches](https://learn.microsoft.com/en-us/windows/win32/etw/cswitch).
WPR, xperf and WPA are optional and unused. Run the synthetic tests on any
.NET 8 development machine.

```powershell
dotnet build -c Release
dotnet bin/Release/net8.0/SchedulingProbe.dll selftest
dotnet bin/Release/net8.0/SchedulingProbe.dll observe $xrayPid $tunPid $outputPath
```

1. Launch the observer after both child processes are running. Wait for
   `READY` on stdout. The observer has then received at least one switch
   from every active logical processor and checked both process handles.
2. Keep both processes alive. Write each decimal `QueryPerformanceCounter`
   value to stdin immediately, one per line, and flush. At the end, save the
   same 2 to 721 boundaries from the UDP samples to `<outputPath>.bounds`,
   one per line, and close the file. The observer compares the two sequences.
   [Stopwatch uses the same QPC clock](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps).
3. Send `STOP` and a newline on stdin. The observer waits for a trailing
   switch on each processor, stops its own session by handle, drains the
   consumer and writes JSON. EOF also closes the session and aborts the run.
   Close stdin and allow cleanup before terminating a job.

The fixture calls `observe(report, workers, seconds=60)`. Choose a multiple of
five from 5 through 3600. The default yields 12 windows. The measurement loop
must call `runtime_udp_schedule.counter()` in the same execution context at
each boundary, including the first and last. Save its exact integer result as
`scheduler_counter` in the corresponding `report["samples"]["udp"]` record.

The observer holds 32,768 recent target slices in a fixed 768 KiB ring and
sums older slices into per-window counters. Each CPU has its own cursor.
Accounting takes one pass over the switches. No hour-long trace is kept.
If an incoming timestamp splits an already summed slice, `late_boundary`
invalidates the run. The offline self-test covers the original 12 intervals,
a single interval, an intentionally late marker and 21.6 million synthetic
switches over 720 intervals. It checks allocations in the accumulation loop,
excluding the ETW library, process startup, preallocated ring and final JSON.

Each output window contains the scheduled milliseconds of Xray and tun2socks
(`xray_ms`, `tun2socks_ms`), its actual duration (`ms`) and
`cpu_pct = 100 * (xray_ms + tun2socks_ms) / ms`. Slices are clipped to each
half-open window across all CPUs. One fully occupied logical processor counts
as 100%. Concurrent work can exceed 100%. Scheduled time can include guest
pauses and interrupt work during the slice. Keep conventional process CPU
metrics alongside this estimate and compare runs with and without tracing.

The kernel delivers system-wide process, thread and switch events in memory.
Only the two target processes contribute slices. No ETL, stack traces, network
events or identifiers are exported. The random logger name and GUID isolate
the session. The probe never stops a logger by name.

Always require exit code zero, `valid: true` and exactly `seconds / 5` windows.
Each interval must span 4 to 6 seconds. A valid measurement can still exceed
the CPU target. The Python check requires strictly less than 50% in every
window, including the first and last.
Startup, system and I/O errors return nonzero. A completed measurement with
incomplete coverage returns zero and `valid: false` with an empty `windows`
array and a short `reason` code so a batch can finish. Missing bounds, broken switch continuity, a zero
slice total for either continuously loaded process in any window, exits or
[ETW event or buffer loss](https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_properties)
invalidate the measurement. `lost_events` counts events only. A lost buffer
can invalidate a run even when this counter is zero.
