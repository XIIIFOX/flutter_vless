using System.Text.Json.Serialization;

record Window(double xray_ms, double tun2socks_ms, double ms, double cpu_pct);
record Report(bool valid, uint lost_events, Window[] windows,
              [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? reason = null,
              [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] SecondTrace? seconds = null)
{
    public static Report Invalid(string reason, uint lost = 0) => new(false, lost, [], reason);
}

sealed class Scheduler(int processors, long secondFrequency = 0)
{
    internal const int MaxWindows = 720;
    // 768 KiB. Delay accounting briefly so a QPC sample can arrive over the
    // control pipe even if ETW has already delivered a switch after that sample.
    internal const int Capacity = 32768;
    readonly record struct Slice(long Begin, long End, int Cpu, int Owner);
    readonly Slice[] recent = new Slice[Capacity];
    int head, pending;
    readonly long[] last = new long[processors];
    readonly int[] running = new int[processors];
    readonly int[] owner = new int[processors];
    readonly int[] cursor = new int[processors];
    readonly Dictionary<int, int> targets = new();
    readonly long[] xray = new long[MaxWindows], tun = new long[MaxWindows];
    readonly long[] bounds = new long[MaxWindows + 1], through = new long[MaxWindows + 1];
    readonly SecondGrid? seconds = secondFrequency > 0 ? new(secondFrequency) : null;
    int published;
    string? broken;

    // Single control thread writes each boundary once. The ETW callback never
    // blocks on the controller. Finish runs only after the consumer has stopped.
    public bool Publish(long qpc)
    {
        int i = published;
        if (i == bounds.Length || qpc <= 0 || (i > 0 && qpc <= bounds[i - 1])) return false;
        bounds[i] = qpc;
        Volatile.Write(ref published, i + 1);
        return true;
    }

    public void Start(int tid, int process)
    {
        if (process == 0) targets.Remove(tid);
        else targets[tid] = process;
    }

    public void Switch(int cpu, long qpc, int outgoing, int incoming)
    {
        if ((uint)cpu >= (uint)last.Length || qpc <= 0)
        {
            broken = "bad_switch";
            return;
        }
        long begin = last[cpu];
        if (begin != 0)
        {
            if (running[cpu] != outgoing || begin > qpc) broken = "switch_gap";
            if (owner[cpu] != 0 && qpc > begin)
            {
                if (pending == Capacity) Consume();
                recent[(head + pending++) % Capacity] = new(begin, qpc, cpu, owner[cpu]);
            }
        }
        running[cpu] = incoming;
        owner[cpu] = targets.GetValueOrDefault(incoming);
        Volatile.Write(ref last[cpu], qpc);
    }

    // One pass over target slices. Use a cursor per processor because cross-CPU
    // delivery order is immaterial. A long slice can span many windows.
    void Consume()
    {
        var slice = recent[head];
        head = (head + 1) % Capacity;
        pending--;
        var ticks = slice.Owner == 1 ? xray : tun;
        int n = Volatile.Read(ref published);
        if (seconds != null && n > 0)
            seconds.AddSlice(bounds, n, slice.Begin, slice.End, slice.Owner);
        int next = cursor[slice.Cpu];
        long begin = slice.Begin;
        while (next < n && bounds[next] <= begin) next++;
        while (begin < slice.End)
        {
            long end = next < n ? Math.Min(slice.End, bounds[next]) : slice.End;
            if (next > 0 && next <= MaxWindows)
            {
                ticks[next - 1] += end - begin;
                seconds?.AddIntersection(bounds, next - 1, begin, end, slice.Owner);
            }
            if (next == n)
            {
                // A later marker cannot split a slice that has already been
                // summed. Remember the high-water mark to reject such a run.
                if (next <= MaxWindows) through[next] = Math.Max(through[next], end);
                break;
            }
            if (end == bounds[next]) next++;
            begin = end;
        }
        cursor[slice.Cpu] = next;
    }

    public bool Covered(long until)
    {
        for (int i = 0; i < last.Length; i++)
            if (Volatile.Read(ref last[i]) < until) return false;
        return true;
    }

    public Report Finish(long[] expected, long ready, long stop, long frequency, uint lost, uint droppedBuffers)
    {
        if (lost != 0) return Report.Invalid("events_lost", lost);
        if (droppedBuffers != 0) return Report.Invalid("buffers_lost");
        if (broken != null) return Report.Invalid(broken);
        if (frequency <= 0 || expected.Length is < 2 or > MaxWindows + 1)
            return Report.Invalid("bounds_count");
        if (!bounds.AsSpan(0, published).SequenceEqual(expected))
            return Report.Invalid("bounds_mismatch");
        if (ready <= 0 || expected[0] < ready || expected[^1] > stop || !Covered(expected[^1]))
            return Report.Invalid("coverage");
        while (pending != 0) Consume();
        for (int i = 0; i < published; ++i)
            if (through[i] > bounds[i]) return Report.Invalid("late_boundary");

        Window[] windows = new Window[published - 1];
        for (int i = 0; i < windows.Length; ++i)
        {
            long elapsed = bounds[i + 1] - bounds[i];
            double ms = 1000.0 / frequency;
            if (elapsed * ms < 4000 || elapsed * ms > 6000)
                return Report.Invalid("window_duration");
            if (xray[i] == 0 || tun[i] == 0) return Report.Invalid("zero_worker");
            windows[i] = new(xray[i] * ms, tun[i] * ms, elapsed * ms, 100.0 * (xray[i] + tun[i]) / elapsed);
        }
        return new(true, 0, windows, seconds: seconds?.Finish(expected, frequency));
    }
}
