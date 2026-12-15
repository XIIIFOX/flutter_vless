"""Offline checks for four-leg fanout validation."""
import json
import unittest

from fanout_report import CASES, COUNTS, DROPS, PACKETS, RATE, SIZE, STREAMS, check_pressure, parse, validate


def receipts(case):
    mtu, batch, mode = case
    rows = []
    for i in range(1, 4):
        sent = i*5*PACKETS
        q = dict(sessions=STREAMS, peak_sessions=STREAMS, queued=0, peak_queued=2, peak_per_session=1,
                 batch_bytes=720896, peak_batch_bytes=720896, queued_bytes=0, peak_queued_bytes=9000,
                 enqueued=sent+1, forwarded=sent+1, **dict.fromkeys(DROPS, 0))
        rows.append(dict(window=i, seconds=5, elapsed_s=i*5, streams=STREAMS, mtu=mtu,
                         mode=mode, batch=batch, mbit_s=RATE, bytes_each_direction=PACKETS*5*SIZE,
                         rss_bytes=32000000, peak_rss_bytes=32100000, max_gap_ms=10,
                         cpu_pct=53, remaining_cpu_pct=41, client_cpu_pct=12, hev_cpu_pct=11,
                         queue=q, **dict.fromkeys(COUNTS, PACKETS*5)))
    end = dict(rows[-1], passed=True, unique_peers=STREAMS, stage='complete', planned_seconds=15,
               planned_packets=sent, seconds=15, bytes_each_direction=sent*SIZE,
               queue_after_stop=dict(q, sessions=0, batch_bytes=0), **dict.fromkeys(COUNTS, sent))
    return rows, end


class FanoutTest(unittest.TestCase):
    def test_exact_load(self):
        for case in CASES:
            self.assertEqual(validate(case, 15, *receipts(case)), [])

    def test_queue_and_cleanup(self):
        for key in (*DROPS, 'sessions', 'batch_bytes', 'queued', 'queued_bytes', 'forwarded'):
            rows, end = receipts(CASES[0])
            end['queue_after_stop'][key] += 1
            self.assertTrue(validate(CASES[0], 15, rows, end), key)

    def test_drops_and_limit(self):
        for key, value in [('remaining_cpu_pct',50), ('max_gap_ms',1000), ('origin_sent',20),
                           ('mbit_s',40), ('window',1), ('mode','ipv6')]:
            rows, end = receipts(CASES[0])
            rows[1][key] = value
            if key == 'remaining_cpu_pct':
                rows[1]['cpu_pct'] = 62
            self.assertTrue(validate(CASES[0], 15, rows, end), key)

    def test_partial_or_malformed_result(self):
        for log in ('', 'FV_UDP_FANOUT={}', 'FV_UDP_FANOUT={"seconds":NaN}'):
            result, _ = parse(CASES[0], 15, log, 1)
            self.assertFalse(result['passed'])

    def test_wall_limited_transfer_still_fails_without_inventing_loss(self):
        case = CASES[1]
        rows, end = receipts(case)
        end.update(planned_seconds=30, planned_packets=30*PACKETS, wall_limited=True)
        for r in [*rows, end]:
            r['seconds'] *= 2
            r['elapsed_s'] *= 2
            r['mbit_s'] /= 2
        self.assertEqual(validate(case, 30, rows, end),
                         ['wall limit reached below target volume', 'phase duration or goodput'])

    def test_require_actual_pressure_and_verified_compaction(self):
        case = CASES[1]
        _, end = receipts(case)
        n = 6144
        end.update(rounds=32, packets_per_port=12, crossed_threshold=True, bytes_each_direction=n*1240,
                   origin_bytes=n*1240, **dict.fromkeys(COUNTS,n))
        for key in ('queue', 'queue_after_stop'):
            end[key].update(peak_queued=12, peak_per_session=12, enqueued=n+1, forwarded=n+1,
                            compact_attempts=1, compacted=1)
        def verify():
            return check_pressure(case, 'FV_UDP_PRESSURE='+json.dumps(end), 0)['passed']
        self.assertTrue(verify())
        end['queue']['compacted'] = 0
        self.assertFalse(verify())
        end['queue']['compact_attempts'] = 0
        self.assertFalse(verify())


if __name__ == '__main__':
    unittest.main()
