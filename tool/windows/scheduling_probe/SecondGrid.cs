// All offsets refer to the first actual marker, never the nominal wall clock.
record TickSpan(long begin, long end, long xray_ticks, long tun2socks_ticks);
record SecondTrace(long frequency, long first, TickSpan[] bins, TickSpan[] intersections);

sealed class SecondGrid(long frequency)
{
    // Only the 180 s pilots opt in. A valid 5 s window spans at most 6 s,
    // touching at most seven 1 s bins. Never allocate in the event callback.
    const int Windows = 36, Width = 7;
    struct Ticks
    {
        long xray, tun;
        public void Add(long ticks, int owner)
        {
            if (owner == 1) xray += ticks;
            else tun += ticks;
        }
        public readonly TickSpan Span(long begin, long end) => new(begin, end, xray, tun);
    }

    readonly Ticks[] bins = new Ticks[6 * Windows], parts = new Ticks[Width * Windows];
    bool invalid;

    // Direct integration before the scheduler splits a slice by sample.
    // A subsequently published marker inside consumed time fails the
    // scheduler's late_boundary check, including the first and last markers.
    public void AddSlice(long[] bounds, int published, long begin, long end, int owner)
    {
        if (published > Windows) end = Math.Min(end, bounds[Windows]);
        begin = Math.Max(0, begin - bounds[0]);
        end -= bounds[0];
        while (begin < end)
        {
            long i = begin / frequency;
            if (i >= bins.Length) { invalid = true; return; }
            long stop = Math.Min(end, (i + 1) * frequency);
            bins[i].Add(stop - begin, owner);
            begin = stop;
        }
    }

    // Independent intersection totals from the original 5 s calculation.
    // The exported spans allow replay against BOTH sets of integer totals.
    public void AddIntersection(long[] bounds, int window, long begin, long end, int owner)
    {
        if (window >= Windows) return; // post-load drain
        long first = (bounds[window] - bounds[0]) / frequency;
        begin -= bounds[0];
        end -= bounds[0];
        while (begin < end)
        {
            long i = begin / frequency;
            if (i < first || i - first >= Width) { invalid = true; return; }
            long stop = Math.Min(end, (i + 1) * frequency);
            parts[window * Width + (i - first)].Add(stop - begin, owner);
            begin = stop;
        }
    }

    public SecondTrace? Finish(long[] bounds, long hz)
    {
        if (invalid || hz != frequency || bounds.Length != Windows + 1) return null;
        long elapsed = bounds[^1] - bounds[0];
        var direct = new List<TickSpan>();
        var overlaps = new List<TickSpan>();
        for (long b = 0; b < elapsed; b += frequency)
            direct.Add(bins[b / frequency].Span(b, Math.Min(b + frequency, elapsed)));
        for (int w = 0; w < Windows; w++)
        {
            long begin = bounds[w] - bounds[0], end = bounds[w + 1] - bounds[0];
            int index = w * Width;
            while (begin < end)
            {
                long stop = Math.Min(end, (begin / frequency + 1) * frequency);
                overlaps.Add(parts[index++].Span(begin, stop));
                begin = stop;
            }
        }
        return new(frequency, bounds[0], direct.ToArray(), overlaps.ToArray());
    }
}
