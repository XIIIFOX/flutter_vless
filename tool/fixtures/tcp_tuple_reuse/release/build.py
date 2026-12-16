#!/usr/bin/env python3
"""Build a DEX JAR for a separate Android shell client. No APK or device changes."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


def build(sdk, java, dest):
    android = sdk / "platforms/android-35/android.jar"
    d8 = sdk / "build-tools/35.0.0/d8"
    source = Path(__file__).with_name("Probe.java")
    env = os.environ.copy()
    if java:
        env["JAVA_HOME"] = str(java)
    javac = java / "bin/javac" if java else "javac"
    with tempfile.TemporaryDirectory(prefix="vless-release-client-") as directory:
        work = Path(directory)
        subprocess.run([javac, "--release", "11", "-cp", android, "-d", work, source],
                       check=True, env=env)
        jar = work / "probe.jar"
        subprocess.run([d8, "--min-api", "29", "--lib", android, "--output", jar,
                        *sorted(work.rglob("*.class"))], check=True, env=env)
        with zipfile.ZipFile(jar) as dex:
            if dex.namelist() != ["classes.dex"] or dex.testzip():
                raise RuntimeError("Unexpected client DEX archive")
        with jar.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    print(hashlib.sha256(dest.read_bytes()).hexdigest(), dest)


if __name__ == "__main__":
    studio = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New .jar file in an existing directory")
    parser.add_argument("--sdk", type=Path, default=os.environ.get("ANDROID_HOME")
                        or os.environ.get("ANDROID_SDK_ROOT") or Path.home() / "Library/Android/sdk")
    parser.add_argument("--java", type=Path, default=os.environ.get("JAVA_HOME")
                        or (studio if studio.is_dir() else None))
    args = parser.parse_args()
    build(args.sdk, args.java, args.out)
