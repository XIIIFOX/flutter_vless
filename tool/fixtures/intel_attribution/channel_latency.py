"""Join Go runnable latency and GC pause counts to Mac UDP CPU windows."""
from pathlib import Path
import subprocess

from intel_history import require

BOUNDS_NS = (65536, 1048576, 16777216, 67108864, 1073741824)
LABELS = ('observations',) + tuple('ge_' + str(n) + 'ns' for n in BOUNDS_NS)
KINDS = ('runnable', 'gc_pause')
# Require actual Go histogram boundaries. Do not assign a long event to
# a threshold if its bucket merely overlaps that threshold. Use float64
# seconds as returned by the Go API, converting integral ns tolerantly.
COUNTS = """
func probeLatency(v metrics.Value) []uint64 {
    if v.Kind() != metrics.KindFloat64Histogram { return nil }
    h := v.Float64Histogram()
    bounds := [...]float64{BOUNDS}
    counts := make([]uint64,len(bounds)+1)
    j := 0
    for i, n := range h.Counts {
        if j<len(bounds) && h.Buckets[i]*1e9 >= bounds[j]-0.01 {
            if h.Buckets[i]*1e9 > bounds[j]+0.01 {return nil}
            j++
        }
        // First column is the total, then cumulative upper tails.
        if n>0 {
            for k:=0; k<=j; k++ {counts[k]+=n}
        }
    }
    if j != len(bounds) {return nil}
    return counts
}
""".replace('BOUNDS', ', '.join(map(str,BOUNDS_NS)))


def install(source):
    """Called after the original producer, queue and batch input checks."""
    path = Path(source)
    raw = path.read_text()
    edits = [
        ('type desktopVPNRuntimeMetrics struct {',
         'type desktopVPNRuntimeMetrics struct {\nRunnable []uint64 `json:"runnable"`\n'
         'GCPause []uint64 `json:"gc_pause"`'),
        ('\t\tgoCPUIdle\n\t)', '\t\tgoCPUIdle\nrunLatencies\ngcPauses\n\t)'),
        ('samples := [...]metrics.Sample{', 'samples := [...]metrics.Sample{\n'
         'runLatencies: {Name: "/sched/latencies:seconds"},\n'
         'gcPauses: {Name: "/sched/pauses/total/gc:seconds"},'),
        ('snapshot := desktopVPNRuntimeMetrics{', 'snapshot := desktopVPNRuntimeMetrics{\n'
         'Runnable:probeLatency(samples[runLatencies].Value),\n'
         'GCPause:probeLatency(samples[gcPauses].Value),'),
    ]
    if 'probeLatency(' in raw or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError('Expected a fresh private metrics file')
    for key, value in edits:
        if raw.count(key) != 1:
            raise ValueError('Wrong Go latency metrics template')
        raw = raw.replace(key, value)
    path.write_text(subprocess.check_output(['gofmt'],input=raw + COUNTS,text=True))


def latency_delta(a, b):
    """Derive upper-tail counts, rejecting impossible per-bucket decreases."""
    def counts(sample, key):
        row = sample.get(key)
        require(isinstance(row,list) and len(row)==len(LABELS) and
                all(type(v) is int and v>=0 for v in row) and
                all(x>=y for x,y in zip(row,row[1:])), 'invalid Go latency distribution')
        return row

    result = {}
    for key in KINDS:
        change = [y-x for x,y in zip(counts(a,key),counts(b,key))]
        require(change[-1]>=0 and all(x>=y for x,y in zip(change,change[1:])),
                'negative Go latency bucket')
        result.update({key+'_'+label:n for label,n in zip(LABELS,change)})
    return result


def latency_report(samples):
    for a,b in zip(samples,samples[1:]):
        latency_delta(a['go'],b['go'])
    overall = latency_delta(samples[0]['go'],samples[-4]['go'])
    require(all(overall[key+'_observations']>0 for key in KINDS), 'empty Go latency data')
    return overall
