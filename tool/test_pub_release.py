"""Regression checks for the 1.1.9 pub.dev score and stale Example lockfile."""

from contextlib import redirect_stderr, redirect_stdout
import io
import unittest

from pub_release import check_archive, check_dependencies, check_score


def dependency(name="archive", current="4.8.3", available="4.8.3", latest="4.8.3",
               kind="direct", overridden=False):
    return {"packages": [{
        "package": name,
        "kind": kind,
        "isDiscontinued": False,
        "current": {"version": current, "overridden": overridden},
        "upgradable": {"version": available},
        "latest": {"version": latest},
    }]}


class PubReleaseTests(unittest.TestCase):
    def score(self, points, maximum=160, version="1.1.9+1"):
        data = {
            "packageName": "flutter_vless", "packageVersion": version,
            "scores": {"grantedPoints": points, "maxPoints": maximum},
            "report": {"sections": []},
        }
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            check_score(data, "flutter_vless", "1.1.9+1")

    def test_only_a_full_report_for_the_requested_build_passes(self):
        self.score(160)
        for args in [(150,), (0, 0), (160, 170), (160, 160, "1.1.9")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.score(*args)

    def test_generated_test_files_and_size_regressions_block_upload(self):
        clean = ("├── example\n│   └── main.dart (<1 KB)\n"
                 "Total compressed archive size: 709 KB.\nPackage has 0 warnings.")
        with redirect_stdout(io.StringIO()):
            check_archive("flutter_vless_macos", "1.1.9+1", clean)
        for listing in (clean.replace("709 KB", "15 MB"), "├── build\n" + clean,
                        "│ └── 123.cache.dill.track.dill (46 MB)\n" + clean,
                        clean.replace("main.dart", "missing.txt")):
            with self.subTest(listing=listing), self.assertRaises(ValueError):
                check_archive("flutter_vless_macos", "1.1.9+1", listing)

    def test_only_the_expected_build_number_hint_is_accepted(self):
        message = ("└── main.dart (1 KB)\nTotal compressed archive size: 709 KB.\n"
                   "* The previous version is 1.1.9+1.\n"
                   "  It seems you are not publishing an incremental update.\n"
                   "Package has 0 warnings and 1 hint.")
        with redirect_stdout(io.StringIO()):
            check_archive("flutter_vless_macos", "1.1.9+2", message)
        for bad in (message.replace("+1.", "+3."), message.replace("1 hint", "2 hints"),
                    message.replace("0 warnings", "1 warning"),
                    message.replace("incremental update", "unrelated hint")):
            with self.subTest(message=bad), self.assertRaises(ValueError):
                check_archive("flutter_vless_macos", "1.1.9+2", bad)

    def test_example_must_refresh_its_transitive_archive_lock(self):
        with self.assertRaisesRegex(ValueError, "archive"):
            check_dependencies(dependency(current="4.8.0", kind="transitive"), workspace=True)

    def test_direct_constraints_must_accept_the_latest_stable_release(self):
        with self.assertRaisesRegex(ValueError, "xml"):
            check_dependencies(dependency("xml", "6.6.1", "6.6.1", "7.4.0"), workspace=False)

    def test_sdk_pinned_transitive_packages_do_not_trigger_overrides(self):
        check_dependencies(dependency("test_api", "0.7.14", "0.7.14", "0.7.16", "devTransitive"),
                           workspace=False)

    def test_federated_overrides_are_only_allowed_in_the_workspace(self):
        report = dependency("flutter_vless_android", overridden=True)
        check_dependencies(report, workspace=True)
        with self.assertRaisesRegex(ValueError, "override"):
            check_dependencies(report, workspace=False)
        with self.assertRaisesRegex(ValueError, "override"):
            check_dependencies(dependency(overridden=True), workspace=True)


if __name__ == "__main__":
    unittest.main()
