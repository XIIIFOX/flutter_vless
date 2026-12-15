record Window(double xray_ms, double tun2socks_ms, double ms, double cpu_pct);
record Report(bool valid, uint lost_events, Window[] windows);

sealed class Scheduler(int processors)
{
    // One writer, the ETW callback. The controller polls only the last timestamp per CPU.
    readonly long[] last = new long[processors];
    readonly int[] running = new int[processors];
    readonly int[] owner = new int[processors];
    readonly Dictionary<int, int> targets = new();
    readonly List<(long Start, long End, int Owner)> slices = new();
    bool broken;

    public void Start(int tid, int process)
    {
        if (process == 0) targets.Remove(tid);
        else targets[tid] = process;
    }

    public void Switch(int cpu, long qpc, int outgoing, int incoming)
    {
        if ((uint)cpu >= (uint)last.Length || qpc <= 0)
        {
            broken = true;
            return;
        }
        long begin = last[cpu];
        if (begin != 0)
        {
            if (running[cpu] != outgoing || begin > qpc) broken = true;
            if (owner[cpu] != 0 && qpc > begin) slices.Add((begin, qpc, owner[cpu]));
        }
        running[cpu] = incoming;
        owner[cpu] = targets.GetValueOrDefault(incoming);
        Volatile.Write(ref last[cpu], qpc);
    }

    public bool Covered(long until)
    {
        for (int i = 0; i < last.Length; i++)
            if (Volatile.Read(ref last[i]) < until) return false;
        return true;
    }

    public Report Finish(long[] bounds, long ready, long stop, long frequency, uint lost, uint droppedBuffers)
    {
        Report invalid = new(false, lost, []);
        if (broken || lost != 0 || droppedBuffers != 0 || frequency <= 0 || bounds.Length != 13 ||
            ready <= 0 || bounds[0] < ready || bounds[^1] > stop || !Covered(bounds[^1]))
            return invalid;
        Window[] windows = new Window[12];
        for (int i = 0; i < windows.Length; ++i)
        {
            long left = bounds[i], right = bounds[i + 1];
            if (left >= right) return invalid;
            long x = 0, t = 0;
            foreach (var slice in slices)
            {
                long part = Math.Min(slice.End, right) - Math.Max(slice.Start, left);
                if (part <= 0) continue;
                if (slice.Owner == 1) x += part;
                else t += part;
            }
            // This probe is only for the continuously loaded two-process test.
            if (x == 0 || t == 0) return invalid;
            double ms = 1000.0 / frequency;
            windows[i] = new(x * ms, t * ms, (right - left) * ms, 100.0 * (x + t) / (right - left));
        }
        return new(true, 0, windows);
    }
}
