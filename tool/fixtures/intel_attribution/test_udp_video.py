"""Verify the download generator and the receiver-side accounting."""
import unittest
from udp_video import PAYLOAD, PPS, SECONDS, TARGET, generate, validate


def receipts():
    def row(t):
        return dict(seconds=t, sent=PPS*t, received=PPS*t, bytes=PPS*t*PAYLOAD,
                    mbit_s=TARGET, offered_mbit_s=TARGET, bad_packets=0, duplicates=0, reordered=0,
                    cpu_pct=57, origin_cpu_pct=5, client_cpu_pct=7, remaining_cpu_pct=45,
                    hev_cpu_pct=9, peak_rss_bytes=4096, rss_bytes=4000, max_gap_ms=80)
    return ([dict(row(5),window=i+1) for i in range(SECONDS//5)],
            dict(row(SECONDS),planned_packets=PPS*SECONDS,planned_seconds=SECONDS,passed=True,
                 sender_seconds=SECONDS, sent_by_100ms=[PPS*SECONDS],unsent=0,lost=0))


class VideoTest(unittest.TestCase):
    def test_isolated_reply(self):
        text = generate()
        self.assertNotIn('print("ORIGIN reply=', text)
        self.assertIn('MSG_DONTWAIT, $0, senderLength',text)
        self.assertEqual(text.count('try runVideo('),1)

    def test_windows(self):
        rows,end = receipts()
        self.assertEqual(validate(rows,end),[])
        for r in (rows[1],end):
            delta = 5 if r is not end else 5/len(rows)
            r['remaining_cpu_pct'] += delta
            r['cpu_pct'] += delta
        self.assertEqual(validate(rows,end),['CPU limit in 2'])

    def test_full_rate_with_one_missing_packet(self):
        rows,end = receipts()
        for r in (rows[0],end):
            r['received'] -= 1
            r['bytes'] -= PAYLOAD
            r['mbit_s'] = 8*r['bytes']/r['seconds']/1e6
        end['lost'] = 1
        self.assertEqual(validate(rows,end),['inexact delivery'])
        end['lost'] = 0
        with self.assertRaises(ValueError):
            validate(rows,end)


if __name__ == '__main__':
    unittest.main()
