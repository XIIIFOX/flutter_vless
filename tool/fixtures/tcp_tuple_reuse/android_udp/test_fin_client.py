"""Check client/server separation and contain the TCP FIN probe to paired runs."""
from pathlib import Path
import tempfile
import unittest

from build import sources
from fin_probe import client as fin


class FixtureFINTests(unittest.TestCase):
    def test_only_client_process_changes(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                sources(work, True, False, True, combined=True, client_pool32=True)
                file = work / "XrayChain.java"
                fin.prepare(file, "on" if enabled else "off")
                text = file.read_text()
                self.assertEqual(text.count('"client".equals(role)'), 2)
                self.assertEqual(text.count('"libxrayfin.so"'), 1)
                self.assertIn('put("FLUTTER_VLESS_FIXTURE_SOCKS_FIN", "%d")' % enabled, text)
                self.assertIn("new Child(role, process, pid, builder.command().get(0))", text)
                with self.assertRaises(ValueError):
                    fin.prepare(file, "on")

    def test_dex_switch_and_version(self):
        dex = b"fin_mode fin_ok fin_errors FV_FIXTURE_FIN=ok libxrayfin.so FLUTTER_VLESS_FIXTURE_SOCKS_FIN fin-on"
        fin.verify_dex(dex, "on")
        fin.verify_dex(b"old", None)
        for payload, arm in [(dex, None), (dex, "off"), (dex+b" fin-off", "on"), (b"fin-on", "on")]:
            with self.assertRaises(ValueError):
                fin.verify_dex(payload, arm)

    def test_counter_and_pin(self):
        for arm, expected in (("fin-off",0), ("fin-on",600)):
            source = dict(fin_mode=arm, fin_ok=expected, fin_errors=0, fin_client_sha256=fin.SHA)
            for flag in ("client-pool32", "client-uplink2"):
                base = dict(passed=True, tcp_client_control=flag)
                trial = dict(base)
                fin.audit(source, trial)
                self.assertTrue(trial["passed"])
                for bad in [dict(fin_errors=1), dict(fin_ok=expected+1), dict(fin_ok=abs(expected-1))]:
                    result = dict(base)
                    fin.audit(dict(source, **bad), result)
                    self.assertFalse(result["passed"])
                for bad in [dict(fin_client_sha256="bad"), dict(fin_ok=True), dict(fin_mode="")]:
                    with self.assertRaises(ValueError):
                        fin.audit(dict(source, **bad), dict(base))
                with self.assertRaises(ValueError):
                    fin.audit(source, dict(passed=True))
