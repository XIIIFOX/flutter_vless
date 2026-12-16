using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using Microsoft.Diagnostics.Tracing;

static class Program
{
    static int Main(string[] args)
    {
        if (args is ["selftest"]) return SelfTest.Run();
        if (args is not ["observe" or "observe-seconds", _, _, _]) return 2;
        Report report = Report.Invalid("observer_error");
        int status = 0;
        try
        {
            using var xray = Process.GetProcessById(int.Parse(args[1], CultureInfo.InvariantCulture));
            using var tun = Process.GetProcessById(int.Parse(args[2], CultureInfo.InvariantCulture));
            if (xray.Id == tun.Id || xray.Id <= 0 || tun.Id <= 0) throw new InvalidDataException();
            // Keep handles to the original processes so restarts cannot substitute a new PID owner.
            _ = xray.Handle;
            _ = tun.Handle;
            report = Observe(xray, tun, args[3] + ".bounds", args[0] == "observe-seconds");
        }
        catch (Exception ex)
        {
            status = 1;
            Console.Error.WriteLine($"Scheduler unavailable ({ex.GetType().Name}, 0x{ex.HResult:X})");
        }
        File.WriteAllText(args[3], JsonSerializer.Serialize(report));
        return status;
    }

    static Report Observe(Process xray, Process tun, string path, bool seconds)
    {
        using var session = new KernelSession();
        using var source = new ETWTraceEventSource(session.Name, TraceEventSourceType.Session);
        int processors = KernelSession.ProcessorCount;
        if (processors is < 1 or > 64 || !Stopwatch.IsHighResolution)
            throw new InvalidOperationException();
        var scheduler = new Scheduler(processors, seconds ? Stopwatch.Frequency : 0);
        int Owner(int pid) => pid == xray.Id ? 1 : pid == tun.Id ? 2 : 0;
        foreach (Process process in new[] { xray, tun })
        {
            process.Refresh();
            if (process.Threads.Count == 0) throw new InvalidOperationException();
            foreach (ProcessThread thread in process.Threads)
                scheduler.Start(thread.Id, Owner(process.Id));
        }
        var kernel = source.Kernel;
        kernel.ThreadStart += e => scheduler.Start(e.ThreadID, Owner(e.ProcessID));
        kernel.ThreadDCStart += e => scheduler.Start(e.ThreadID, Owner(e.ProcessID));
        kernel.ThreadStop += e => scheduler.Start(e.ThreadID, 0);
        // Match raw QueryPerformanceCounter ticks from Python, with no conversion
        // through session-relative double milliseconds.
#pragma warning disable CS0618
        kernel.ThreadCSwitch += e => scheduler.Switch(e.ProcessorNumber, e.TimeStampQPC,
                                                       e.OldThreadID, e.NewThreadID);
#pragma warning restore CS0618
        var consumer = Task.Factory.StartNew(() => source.Process(), TaskCreationOptions.LongRunning);
        bool WaitForCoverage(long until)
        {
            long deadline = Stopwatch.GetTimestamp() + Stopwatch.Frequency * 5;
            while (!scheduler.Covered(until))
            {
                if (consumer.IsCompleted || Stopwatch.GetTimestamp() > deadline) return false;
                Thread.Sleep(100);
                session.Flush();
            }
            return !consumer.IsCompleted;
        }

        if (!WaitForCoverage(Stopwatch.GetTimestamp()) || session.Lost != 0 || session.BuffersLost != 0 ||
            xray.HasExited || tun.HasExited) throw new InvalidOperationException();
        long ready = Stopwatch.GetTimestamp();
        Console.WriteLine("READY");
        Console.Out.Flush();
        string? command;
        bool markersValid = true;
        while ((command = Console.ReadLine()) != null && command != "STOP")
        {
            if (!long.TryParse(command, NumberStyles.None, CultureInfo.InvariantCulture, out long stamp) ||
                !scheduler.Publish(stamp)) markersValid = false;
        }
        long stop = Stopwatch.GetTimestamp();
        if (command == null) throw new EndOfStreamException();
        long[] bounds = File.ReadLines(path).Take(Scheduler.MaxWindows + 2)
            .Select(s => long.TryParse(s, NumberStyles.None, CultureInfo.InvariantCulture, out long stamp)
                ? stamp : 0L).ToArray();
        bool complete = WaitForCoverage(stop);
        session.Dispose();
        if (!consumer.Wait(TimeSpan.FromSeconds(4)) || !consumer.Result)
            return Report.Invalid("consumer_stopped", session.Lost);
        if (session.Lost > 0) return Report.Invalid("events_lost", session.Lost);
        if (session.BuffersLost > 0) return Report.Invalid("buffers_lost");
        if (!complete) return Report.Invalid("coverage");
        if (xray.HasExited || tun.HasExited) return Report.Invalid("worker_exited");
        if (!markersValid) return Report.Invalid("bounds_order");
        return scheduler.Finish(bounds, ready, stop, Stopwatch.Frequency, session.Lost, session.BuffersLost);
    }
}
