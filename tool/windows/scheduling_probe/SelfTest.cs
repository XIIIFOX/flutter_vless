using System.Text.Json;

static class SelfTest
{
    static void Check(bool ok)
    {
        if (!ok) throw new InvalidOperationException("selftest");
    }

    public static int Run()
    {
        Check(KernelSession.LayoutValid);
        // Parallel slices start before the first boundary, straddle 11 windows and
        // end after the last. One logical core is 100%, two busy cores are 200%.
        var bounds = Enumerable.Range(1, 13).Select(i => i * 5000L).ToArray();
        Scheduler Trace(bool mismatch = false, bool shortTail = false)
        {
            var s = new Scheduler(2);
            foreach (long boundary in bounds) Check(s.Publish(boundary));
            s.Start(11, 1);
            s.Start(22, 2);
            s.Switch(0, 1000, 0, 11);
            s.Switch(1, 2000, 0, 22);
            Check(s.Covered(1000) && !s.Covered(2000));
            s.Switch(0, 6750, mismatch ? 9 : 11, 0);
            s.Start(11, 0);
            s.Switch(0, 7250, 0, 11);
            s.Start(33, 1);
            s.Switch(0, 8500, 11, 33);
            s.Switch(0, 66000, 33, 0);
            if (!shortTail) s.Switch(1, 67000, 22, 0);
            return s;
        }

        var s = Trace();
        Report Finish(Scheduler input, uint lost = 0, uint buffers = 0) =>
            input.Finish(bounds, 3000, 65000, 1000, lost, buffers);
        Report r = Finish(s);
        Check(r.valid && r.windows.Length == 12);
        Check(r.windows[0] == new Window(3250, 5000, 5000, 165));
        Check(r.windows.Skip(1).All(w => w == new Window(5000, 5000, 5000, 200)));
        Check(!Finish(Trace(mismatch: true)).valid && !Finish(Trace(shortTail: true)).valid);
        Check(!Finish(s, buffers: 1).valid && !Finish(s, lost: 1).valid);
        Check(JsonSerializer.Serialize(Finish(s, lost: 7)) ==
              "{\"valid\":false,\"lost_events\":7,\"windows\":[],\"reason\":\"events_lost\"}");
        Check(!s.Finish(bounds[..12], 3000, 65000, 1000, 0, 0).valid);
        Check(!s.Finish(bounds, 5500, 65000, 1000, 0, 0).valid);
        bounds[3] = bounds[2];
        Check(!Finish(s).valid);
        // Typical low utilization, variable QPC window lengths, one CPU.
        var low = new Scheduler(1);
        low.Start(11, 1);
        low.Start(22, 2);
        bounds[3] = 20000;
        bounds[^1] += 1000;
        for (int i = 0; i < 12; i++)
        {
            long start = bounds[i];
            low.Switch(0, start, 0, 11);
            low.Switch(0, start + 1250, 11, 22);
            low.Switch(0, start + 1750, 22, 0);
        }
        low.Switch(0, 67000, 0, 11);
        foreach (long boundary in bounds) Check(low.Publish(boundary));
        Report result = low.Finish(bounds, 5000, 66000, 1000, 0, 0);
        Check(result.valid && result.windows[0].cpu_pct == 35 && result.windows[^1].ms == 6000);
        Check(Math.Abs(result.windows[^1].cpu_pct - 175000.0 / 6000) < 1e-8);
        StreamedHour();
        LateMarker();
        PilotSeconds();
        Console.WriteLine("Scheduling probe selftest passed");
        return 0;
    }

    static void PilotSeconds()
    {
        const long first = 9007199254740993, hz = 1000;
        var bounds = Enumerable.Range(0, 37).Select(i => first + i * 5000).ToArray();
        bounds[1]++;           // 5 s + 1 tick
        bounds[2] += 1001;    // 6 s, touching seven 1 s bins
        bounds[3]++;           // 4 s
        bounds[^1]++;          // preserve a 1 tick tail
        var s = new Scheduler(2, hz);
        s.Start(11, 1);
        s.Start(22, 2);
        // Keep one long slice spanning the entire trial. The other CPU
        // switches often enough to require accounting before the final mark.
        s.Switch(0, first - 50, 0, 11);
        s.Switch(1, first - 2, 0, 22);
        s.Switch(1, first, 22, 0);
        int next = 0;
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (long t = first; t <= bounds[^1] + 10; t += 2)
        {
            s.Switch(1, t, 0, 22);
            s.Switch(1, t + 1, 22, 0);
            if (next < bounds.Length && t >= bounds[next]) Check(s.Publish(bounds[next++]));
        }
        Check(GC.GetAllocatedBytesForCurrentThread() - before < 1024 * 1024);
        s.Switch(0, bounds[^1] + 100, 11, 0);
        var report = s.Finish(bounds, first, bounds[^1], hz, 0, 0);
        Check(report.valid && report.seconds != null);
        var detail = report.seconds!;
        Check(detail.frequency == hz && detail.first == first && detail.bins.Length == 181);
        Check(detail.bins.Take(180).All(b => b.xray_ticks == 1000 && b.tun2socks_ticks == 500));
        Check(detail.bins[^1] == new TickSpan(180000, 180001, 1, 1));
        Check(detail.intersections[5] == new TickSpan(5000, 5001, 1, 1));
        Check(detail.intersections[6] == new TickSpan(5001, 6000, 999, 499));
        Check(detail.intersections[12] == new TickSpan(11000, 11001, 1, 1));
        Check(detail.intersections.Sum(r => r.xray_ticks) == 180001);
        Check(detail.intersections.Sum(r => r.tun2socks_ticks) == 90001);
        Check(report.windows[1] == new Window(6000, 3000, 6000, 150));
        Check(s.Finish(bounds, first, bounds[^1], hz, 1, 0).seconds == null);
    }

    static void StreamedHour()
    {
        const long frequency = 10_000_000;
        long[] bounds = Enumerable.Range(1, 721).Select(i => i * 5 * frequency).ToArray();
        var trace = new Scheduler(1);
        trace.Start(11, 1);
        trace.Start(22, 2);
        // 21.6M switches. The controller publishes each marker only after
        // some events have crossed it, exercising the delayed accounting.
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (int i = 0; i < 720; i++)
        {
            for (int j = 0; j < 10_000; j++)
            {
                long t = bounds[i] + j * 5000L;
                trace.Switch(0, t, 0, 11);
                trace.Switch(0, t + 1250, 11, 22);
                trace.Switch(0, t + 1750, 22, 0);
                if (j == 9) Check(trace.Publish(bounds[i]));
            }
        }
        Check(GC.GetAllocatedBytesForCurrentThread() - before < 1024 * 1024);
        trace.Switch(0, bounds[^1] + 1, 0, 11);
        Check(trace.Publish(bounds[^1]));
        Check(!trace.Publish(bounds[^1] + 1));
        var result = trace.Finish(bounds, 1, bounds[^1], frequency, 0, 0);
        Check(result.valid && result.windows.Length == 720);
        Check(result.windows.All(w => w == new Window(1250, 500, 5000, 35)));
        Check(trace.Finish([.. bounds, bounds[^1] + 1], 1, bounds[^1], frequency, 0, 0).reason == "bounds_count");
    }

    static void LateMarker()
    {
        var trace = new Scheduler(1);
        trace.Start(11, 1);
        trace.Start(22, 2);
        Check(trace.Publish(1000));
        Check(!trace.Publish(1000) && !trace.Publish(999));
        trace.Switch(0, 1000, 0, 11);
        trace.Switch(0, 2000, 11, 22);
        trace.Switch(0, 6100, 22, 0);
        for (int i = 0; i < Scheduler.Capacity; ++i)
        {
            trace.Switch(0, 6200 + i * 2, 0, 11);
            trace.Switch(0, 6201 + i * 2, 11, 0);
        }
        Check(trace.Publish(6000));
        Check(trace.Finish([1000, 6000], 900, 6000, 1000, 0, 0).reason == "late_boundary");

        var one = new Scheduler(1);
        one.Start(11, 1);
        one.Start(22, 2);
        one.Switch(0, 500, 0, 11);
        one.Switch(0, 2000, 11, 22);
        one.Switch(0, 6100, 22, 0);
        Check(one.Finish([1000, 6000], 900, 6000, 1000, 0, 0).reason == "bounds_mismatch");
        Check(one.Publish(1000) && one.Publish(6000));
        Check(one.Finish([1000, 6000], 900, 6000, 1000, 0, 0).valid);
        Check(one.Finish([1000, 5900], 900, 6000, 1000, 0, 0).reason == "bounds_mismatch");
    }
}
