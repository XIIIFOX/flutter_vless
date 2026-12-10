import unittest
from unittest.mock import patch
import runtime_tcp_churn as churn
import xray_churn_stats


class ShortConnections(unittest.TestCase):
    def test_receipts_distinguish_direction_and_connection(self):
        for size in (churn.REQUEST_BYTES, churn.RESPONSE_BYTES):
            self.assertEqual(len(churn.payload("test",size)),size)
            self.assertNotEqual(churn.payload("test",size),churn.payload("reply-test",size))
            self.assertNotEqual(churn.payload("test",size),churn.payload("other",size))

    def test_stats_reject_missing_heap_and_handle_proto_zero_fields(self):
        with patch.object(xray_churn_stats.subprocess,"check_output",return_value='{"Alloc":"25","Sys":"100","NumGC":4}'):
            stats=churn.go_stats("xray.exe",19086)
            self.assertEqual((stats["alloc"],stats["numgc"],stats["pausetotalns"]),(25,4,0))
        with patch.object(xray_churn_stats.subprocess,"check_output",return_value='{}'):
            with self.assertRaises(AssertionError):
                churn.go_stats("xray.exe",19086)
