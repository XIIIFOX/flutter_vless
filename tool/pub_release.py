"""Check the monorepo or publish one verified package from the main commit."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {
    name: Path("packages", name)
    for name in (
        "flutter_vless_platform_interface",
        "flutter_vless_android",
        "flutter_vless_macos",
        "flutter_vless_windows",
    )
}
PACKAGES["flutter_vless"] = Path(".")


def run(directory, *args, capture=False):
    return subprocess.run(
        args, cwd=directory, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_dependencies(report, *, workspace):
    """Check direct stable releases and upgrades allowed by the actual SDK."""
    for row in report["packages"]:
        name = row["package"]
        current = row["current"] or {}
        if workspace and name in PACKAGES:
            # Local candidates can be ahead of pub.dev until their turn.
            continue
        require(not current.get("overridden"), f"{name}: unexpected override")
        version = current.get("version")
        available = (row["upgradable"] or {}).get("version")
        latest = (row["latest"] or {}).get("version")
        require(version and version == available,
                f"{name}: locked at {version}, upgrade to {available}")
        if row["kind"] in ("direct", "dev"):
            require(not row["isDiscontinued"], f"{name}: discontinued")
            require(version == latest,
                    f"{name}: selected {version}, review latest stable {latest}")


def check_score(report, name, version):
    require((report["packageName"], report["packageVersion"]) == (name, version),
            "pana report does not match the candidate")
    scores = report["scores"]
    total, maximum = scores["grantedPoints"], scores["maxPoints"]
    print(f"{name} {version}: {total}/{maximum} pub points", flush=True)
    for section in report["report"]["sections"]:
        if section["grantedPoints"] < section["maxPoints"]:
            print(section["title"], section["summary"], file=sys.stderr)
    require(maximum >= 160 and total == maximum, "Full pana score required")


def check_package(directory, *, workspace):
    spec = (directory / "pubspec.yaml").read_text()
    name = re.search(r"^name: (\S+)$", spec, re.M)[1]
    description = re.search(r"^description: (.+)$", spec, re.M)[1].strip("\"'")
    require(50 <= len(description) <= 180, f"{name}: review description length")
    paths = ["lib"]
    if name == "flutter_vless":
        paths.append("bin")
    else:
        require((directory / "example/main.dart").is_file(), f"{name}: missing example")
        paths.append("example")
    run(directory, "dart", "format", "--output=none", "--set-exit-if-changed", *paths)
    check_freshness(directory, workspace=workspace)


def check_freshness(directory, *, workspace):
    args = ["dart", "pub", "outdated", "--json", "--show-all"]
    if not workspace:
        args.append("--no-dependency-overrides")
    check_dependencies(json.loads(run(directory, *args, capture=True)), workspace=workspace)


def check_workspace():
    run(ROOT, sys.executable, "tool/test_runtime_version_pins.py")
    for folder in PACKAGES.values():
        print(f"Checking {folder}", flush=True)
        check_package(ROOT / folder, workspace=True)
    check_freshness(ROOT / "example", workspace=True)


def require_main(commit):
    remote = run(ROOT, "git", "ls-remote", "--exit-code", "origin",
                 "refs/heads/main", capture=True).split()[0]
    require(remote == commit, "HEAD must match origin/main to publish")


def release(name, publish):
    commit = run(ROOT, "git", "rev-parse", "HEAD", capture=True).strip()
    require(not run(ROOT, "git", "status", "--porcelain", capture=True),
            "Commit or set aside local changes first")
    if publish:
        require_main(commit)
    print(f"Checking {name} from {commit}", flush=True)
    with tempfile.TemporaryDirectory(prefix="vless-pub-") as work:
        tmp = Path(work)
        source = tmp / "source"
        source.mkdir()
        with subprocess.Popen(["git", "archive", commit], cwd=ROOT, stdout=subprocess.PIPE) as archive:
            subprocess.run(["tar", "-xf", "-", "-C", source], stdin=archive.stdout, check=True)
            require(archive.wait() == 0, "git archive failed")
        run(source, sys.executable, "-B", "tool/test_runtime_version_pins.py")
        package = source / PACKAGES[name]
        spec = (package / "pubspec.yaml").read_text()
        version = re.search(r"^version: (\S+)$", spec, re.M)[1]
        require(not (package / "pubspec_overrides.yaml").exists()
                and not re.search(r"^(dependency_overrides|publish_to):", spec, re.M),
                "Expected pub.dev dependencies without overrides")
        run(package, "dart", "pub", "upgrade", "--no-example")
        check_package(package, workspace=False)
        paths = ["bin", "lib", "test"] if name == "flutter_vless" else ["lib", "example", "test"]
        run(package, "flutter", "analyze", "--no-pub", *paths)
        run(package, "flutter", "test", "--no-pub", "--reporter", "expanded")
        listing = run(package, "dart", "pub", "publish", "--dry-run", capture=True)
        if "Package has 0 warnings." not in listing:
            raise ValueError(listing[-1800:])
        if name == "flutter_vless":
            cover = f"flutter-vless-hero-{version.split('+')[0]}.png"
            images = [cover] + re.findall(r"^    path: screenshots/(\S+)$", spec, re.M)
            for image in images:
                require(image in listing, f"Missing from archive: {image}")
        else:
            require("main.dart" in listing, "Example missing from archive")
        # Use a separate tool project so pana cannot constrain the release.
        (tmp / "pubspec.yaml").write_text(
            "name: release_checker\npublish_to: none\nenvironment:\n"
            "  sdk: ^3.12.0\ndependencies:\n  pana: any\n"
        )
        run(tmp, "dart", "pub", "get")
        report = run(tmp, "dart", "run", "pana:pana", "--json", str(package), capture=True)
        check_score(json.loads(report), name, version)
        if publish:
            require_main(commit)
            run(package, "dart", "pub", "publish", "--force")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["check", *PACKAGES])
    parser.add_argument("--publish", action="store_true", help="Upload one package after all checks")
    args = parser.parse_args()
    if args.target == "check":
        if args.publish:
            parser.error("Select a single package to publish")
        check_workspace()
    else:
        release(args.target, args.publish)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
