"""Compare video-hour CPU peaks without changing a replay's qualification.

Use one or more extracted Actions results directories. Percentages are relative
to one logical core. Process user + system = total. HEV thread time overlaps
both. GC cycle counts are changes to Go's completed counter at sample times.
"""
import argparse
import json
from pathlib import Path

from summarize_macos_video_churn import (WAVES, check, memory_interpretation,
    numeric, receipts, verify_profiles, verify_samples)


SPLIT = ('process_system_cpu_s', 'process_user_cpu_s', 'hev_thread_cpu_s',
         'pure_ack_packets', 'uplink_callbacks', 'down_data_segments',
         'utun_downlink_tcp_payload_bytes_written', 'send_retries_total')


def check_split(rows):
    if not any(k in row for row in rows for k in SPLIT):
        return  # The first video-hour revision recorded only process CPU.
    for row in rows:
        check(all(numeric(row.get(key)) and row[key] >= 0 for key in SPLIT), 'Invalid split counter')
        check(abs(row['process_user_cpu_s'] + row['process_system_cpu_s'] - row['process_cpu_s']) < 1e-5,
              'CPU components do not balance')
    for a, b in zip(rows, rows[1:]):
        check(all(b[key] >= a[key] for key in SPLIT), 'Split counter moved backwards')


def observer_spans(profiles):
    spans = []
    for p in profiles:
        start, end = p['profile_start_video_s'], p['profile_end_video_s']
        if 'vm_start_video_s' in p:
            # A queued walk may start well after the heap file is closed.
            heap, vm = p['heap_end_video_s'], p['vm_start_video_s']
            check(start <= heap <= vm <= p['vm_end_video_s'] == end and
                  numeric(p['vm_thread_cpu_s']) and p['vm_thread_cpu_s'] >= 0,
                  'Invalid asynchronous observer times')
            spans.extend([(start, heap), (vm, end)])
        else:
            check(start <= end, 'Invalid synchronous observer times')
            spans.append((start, end))
    return spans


def interval(a, b):
    start, end = a['video_elapsed_s'], b['video_elapsed_s']
    dt = end - start
    check(dt > 0, 'Non-positive observation interval')

    def rate(key):
        return (b[key] - a[key]) / dt

    result = dict(tick=a['scheduled_tick_s'], start_s=start, duration_s=dt,
                  cpu_pct=100 * rate('process_cpu_s'),
                  packets_s=rate('bridge_up_packets') + rate('bridge_down_packets'),
                  completed_gc=b['go']['gc_cycles'] - a['go']['gc_cycles'],
                  hev_live=[a['hev_live'], b['hev_live']],
                  backpressure=b['bridge_backpressure_waits'] - a['bridge_backpressure_waits'])
    if 'process_system_cpu_s' in a:
        result.update(user_pct=100 * rate('process_user_cpu_s'),
                      system_pct=100 * rate('process_system_cpu_s'),
                      hev_thread_pct=100 * rate('hev_thread_cpu_s'),
                      ack_s=rate('pure_ack_packets'), callbacks_s=rate('uplink_callbacks'),
                      data_segments_s=rate('down_data_segments'),
                      tcp_payload_mbps=8e-6 * rate('utun_downlink_tcp_payload_bytes_written'),
                      send_retries=b['send_retries_total'] - a['send_retries_total'])
    return result


def stats(windows):
    if not windows:
        return {'count': 0}
    ordered = sorted(windows, key=lambda w: w['cpu_pct'])
    return dict(count=len(ordered), peak=ordered[-1],
                p95_pct=ordered[(95 * len(ordered) + 99) // 100 - 1]['cpu_pct'],
                above_50=sum(w['cpu_pct'] > 50 for w in ordered),
                at_least_300=sum(w['cpu_pct'] >= 300 for w in ordered))


def outside_observer(t, u, spans):
    return not any(t < end + 5 and u > start for start, end in spans)


def checkpoint(rows, t, spans):
    a, b = rows[t], rows[t + 5]
    result = interval(a, b)
    result['nominal_5s'] = abs(result['duration_s'] - 5) <= .5
    result['outside_profiles_plus_5s'] = outside_observer(a['video_elapsed_s'], b['video_elapsed_s'], spans)
    return result


def stage(rows, spans):
    summary = {'whole': interval(rows[0], rows[-1])}
    for width, tolerance in [(1, .25), (5, .5)]:
        all_windows, outside = [], []
        for a, b in zip(rows, rows[width:]):
            t, u = a['video_elapsed_s'], b['video_elapsed_s']
            if abs(u - t - width) > tolerance:
                continue  # Neither a stall nor a catch-up tick is a normal rate sample.
            w = interval(a, b)
            all_windows.append(w)
            if outside_observer(t, u, spans):
                outside.append(w)
        summary[f'{width}s'] = dict(all=stats(all_windows), outside_profiles_plus_5s=stats(outside),
                                  off_cadence=len(rows) - width - len(all_windows))
    return summary


def analyze(folder):
    original = json.loads((folder / 'video-churn-summary.json').read_text())
    lines = (folder / 'native-tcp-utun.log').read_text().splitlines()
    rows = receipts(lines, 'MACOS_VIDEO_CHURN_SAMPLE')
    verify_samples(rows)
    profiles = verify_profiles(receipts(lines, 'MACOS_VIDEO_CHURN_PROFILE'), rows)
    spans = observer_spans(profiles.values())
    natural = [r for r in rows if r['phase'] != 'intervention']
    check([r['scheduled_tick_s'] for r in natural] == list(range(-1, 3661)), 'Missing natural ticks')
    check_split(rows)
    video = natural[1:3602]  # Scheduled t=0 through t=3600, with actual timestamps.
    sections = dict(hour=(0, 3600), first_20min=(0, 1200), last_20min=(2400, 3600),
                    last_5min=(3300, 3600), **{f'wave{i}': (t, t + 20) for i, t in enumerate(WAVES, 1)})
    growth = memory_interpretation(natural)['largest_50s_after_20min_including_final_drain']
    warm = profiles['warm']
    return dict(original_qualified=original['qualified'], original_errors=original['errors'],
                max_sample_gap_s=max(b['video_elapsed_s'] - a['video_elapsed_s'] for a, b in zip(video, video[1:])),
                warm_vm_wall_s=warm['vm_read_s'], warm_vm_cpu_s=warm.get('vm_thread_cpu_s'),
                peak_rss_bytes=max(r['rss_bytes'] for r in video),
                max_warm_50s_bytes=growth['delta_footprint_bytes'],
                max_warm_50s_end_s=growth['to']['video_elapsed_s'],
                stages={name: stage(video[a:b+1], spans) for name, (a, b) in sections.items()},
                warm_observation=checkpoint(video, 1200, spans),
                checkpoints=[checkpoint(video, t, spans) for t in (310, 915)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', nargs='+', type=Path, help='Extracted results directory or artifact root')
    args = parser.parse_args()
    print(json.dumps([analyze(p / 'results' if (p / 'results').is_dir() else p) for p in args.results], indent=2))
