import unittest

from check_macos_xray_bindings import DESKTOP, MTU, UDP_RECOVERY, bindings


class BindingTests(unittest.TestCase):
    def test_static_definitions_and_verified_dynamic_imports(self):
        names = DESKTOP
        local = [f"000002 (__TEXT,__text) external _{n}" for n in names]
        self.assertEqual(bindings(local, "", {}, names), dict.fromkeys(names, "defined"))
        imports = dict.fromkeys(names, "host")
        dynamic = [f"(undefined) external _{n} (from flutter_vless_macos)" for n in names]
        linked = "@rpath/flutter_vless_macos.framework/Versions/A/flutter_vless_macos"
        self.assertEqual(bindings(dynamic, linked, imports, names), imports)
        for unchecked in [("", imports), (linked, {})]:
            with self.assertRaises(ValueError):
                bindings(dynamic, *unchecked, names)

    def test_packet_tunnel_requires_both_hev_capabilities(self):
        names = (MTU, UDP_RECOVERY)
        local = [f"000002 (__TEXT,__text) external _{name}" for name in names]
        self.assertEqual(bindings(local, "", {}, names), dict.fromkeys(names, "defined"))
        for missing in names:
            with self.assertRaisesRegex(ValueError, missing):
                bindings([line for line in local if missing not in line], "", {}, names)

    def test_shadowing_fallback_fails_even_when_host_has_real_setters(self):
        weak = [f"000002 (__TEXT,__text) weak external _{n}" for n in DESKTOP]
        with self.assertRaises(ValueError):
            bindings(weak, "flutter_vless_macos.framework/", dict.fromkeys(DESKTOP, "host"), DESKTOP)


if __name__ == "__main__":
    unittest.main()
