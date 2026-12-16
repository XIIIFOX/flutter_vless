"""Repackage the verified ARM64 fixture workers with the isolated UDP harness."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "android"
NATIVE = {
    "libpatched.so": "cd418b66b322bb6f353d549f4705ca5a3aede1283e05b490811387ed3a5e416a",
    "libxray.so": "6a4ef2ad1ae4294a111fb2726a9331193bad5b6216a7bdde92156e35bd01ce48",
    "libstock.so": "45733e869960d48739698288aa7e692e927494071bc6b52e06ecee441af1c49d",
}


def check(payload, sha):
    if hashlib.sha256(payload).hexdigest() != sha:
        raise ValueError("Unexpected input digest")
    return payload


QUEUE_HASH = "73b340249e68385e73009a0e57138dffc6b1061d2eda0cf3eacd90934b85bccd"


CANDIDATE_HASH = "3c35c7e40230a1ae6beb63a36258d0f597d8c75b3917434f00d071f7294187bc"


def pressure_sources(tmp):
    # Keep baseline builds free of the separate sender and server experiment.
    (tmp / "Pressure.java").write_bytes((HERE / "Pressure.java.in").read_bytes())
    for file, target, replacement in (
            ("Launch", "getWindow().addFlags",
             'Pressure.start(arm, getIntent().getStringExtra("pressure"), getIntent().getIntExtra("pause_ms", -1));\n        getWindow().addFlags'),
            ("XrayChain", 'File file = new File(dir, role + ".json");',
             'if ("server".equals(role)) config = Pressure.get().server(config);\n        File file = new File(dir, role + ".json");'),
            ("LocalUdp", "long left;", "due = Pressure.get().due(n, due, previous);\n                long left;"),
            ("LocalUdp", "long t = now();\n                if (cancel",
             "Pressure.get().hold(n);\n                long t = now();\n                if (cancel"),
            ("LocalUdp", "relay.send(packet);", "relay.send(packet);\n                    Pressure.get().sent(now());"),
            ("LocalUdp", "received++;", "received++;\n                Pressure.get().verified(t);"),
            ("LocalUdp", "chain.finish(result);", 'chain.finish(result);\n        result.put("pressure", Pressure.get().report());')):
        path = tmp / (file + ".java")
        text = path.read_text()
        if text.count(target) != 1:
            raise ValueError(f"Unexpected {file} fixture source")
        path.write_text(text.replace(target, replacement))


def sources(tmp, candidate, tcp, pressure):
    chain = check((BASE / "XrayChain.java").read_bytes(),
                  "79122e2f5c37d8f5834f7e6a5e79cb13d64681f252645381dee14815f407d13e").decode()
    if tcp:
        if not candidate:
            raise ValueError("The TCP repeat requires the candidate binary")
        # Keep the original TCP exchanges and six-wave schedule byte-for-byte.
        # Only the list of admissible native library names changes.
        for file, sha in (
                ("Launch.java", "550d2c1ea17a184cb61ad5cd9dc5272a88eed2f4f317c601e66cc30ee909ad9b"),
                ("TupleVpn.java", "7562c171192f5e294fa0f79404ecc126e068efe39f589cb09285215ba16adbc9"),
                ("LocalPeer.java", "868c6ddfa68df014574fa09aad052fa08cc376f5ed9e0592f2c08ed3530b34dc")):
            text = check((BASE / file).read_bytes(), sha).decode()
            (tmp / file).write_text(text.replace("stock|patched|published", "stock|patched|published|candidate"))
        (tmp / "XrayChain.java").write_text(chain)
    else:
        for java in HERE.glob("*.java"):
            text = java.read_text()
            if candidate:
                text = text.replace("stock|patched", "stock|patched|candidate")
            (tmp / java.name).write_text(text)
        before = r'\"udp\":false'
        if chain.count(before) != 1:
            raise ValueError("Unexpected SOCKS inbound")
        chain = chain.replace(before, r'\"udp\":true,\"ip\":\"127.0.0.1\"')
        checkpoint = 'windows.put(row.put("ns", before + (after - before) / 2).put("read_ns", after - before));'
        if chain.count(checkpoint) != 1:
            raise ValueError("Unexpected CPU observation")
        (tmp / "XrayChain.java").write_text(chain.replace(
            checkpoint, checkpoint + "\n        LocalUdp.checkpoint(dir, row);"))
        if pressure:
            pressure_sources(tmp)
    return sorted(tmp.glob("*.java"))


def build(arm64, dest, sdk, tmp, queue=None, candidate=None, tcp=False, pressure=False):
    tools = sdk / "build-tools/35.0.0"
    jar = sdk / "platforms/android-35/android.jar"

    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=tmp)

    run(tools / "apksigner", "verify", arm64)
    manifest = BASE / "AndroidManifest.xml"
    check(manifest.read_bytes(), "a878cd9d997f16963e63918e770a88fbd908f7fc275dff5d568357fb5a5ac4fe")
    java = sources(tmp, candidate, tcp, pressure)
    classes = tmp / "classes"
    classes.mkdir()
    run("javac", "--release", "11", "-cp", jar, "-d", classes, *java)
    run(tools / "d8", "--min-api", "29", "--lib", jar, "--output", tmp, *sorted(classes.rglob("*.class")))
    run(tools / "aapt2", "link", "-I", jar, "--manifest", manifest, "-o", "unsigned.apk")
    with zipfile.ZipFile(arm64) as verified, zipfile.ZipFile(tmp / "unsigned.apk", "a", zipfile.ZIP_DEFLATED) as out:
        out.write(tmp / "classes.dex", "classes.dex")
        for lib, sha in NATIVE.items():
            name = "lib/arm64-v8a/" + lib
            out.writestr(name, check(verified.read(name), sha))
        if candidate:
            out.writestr("lib/arm64-v8a/libcandidate.so", check(candidate.read_bytes(), CANDIDATE_HASH))
        if queue:
            out.writestr("lib/arm64-v8a/libqueue.so", check(queue.read_bytes(), QUEUE_HASH))
    run(tools / "zipalign", "-p", "-f", "4", "unsigned.apk", "aligned.apk")
    run("keytool", "-genkeypair", "-noprompt", "-alias", "fixture", "-keyalg", "RSA",
        "-dname", "CN=Emulator Test", "-validity", "2", "-keystore", "test.jks",
        "-storepass", "android", "-keypass", "android")
    run(tools / "apksigner", "sign", "--ks", "test.jks", "--ks-pass", "pass:android",
        "--out", "udp.apk", "aligned.apk")
    run(tools / "apksigner", "verify", "udp.apk")
    with zipfile.ZipFile(tmp / "udp.apk") as apk:
        expected = dict(NATIVE)
        if candidate:
            expected["libcandidate.so"] = CANDIDATE_HASH
        if queue:
            expected["libqueue.so"] = QUEUE_HASH
        for lib, sha in expected.items():
            name = "lib/arm64-v8a/" + lib
            if apk.namelist().count(name) != 1:
                raise ValueError("Native library count")
            check(apk.read(name), sha)
    with dest.open("xb") as f:
        f.write((tmp / "udp.apk").read_bytes())
    print("Signed fixture SHA-256", hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=Path, required=True, help="Verified Xray-enabled TCP fixture APK")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--queue", type=Path, help="Instrumented worker from queue_build.py")
    parser.add_argument("--candidate", type=Path, help="Pinned non-instrumented forwarder")
    parser.add_argument("--tcp", action="store_true", help="Repeat the original TCP six-wave workload")
    parser.add_argument("--pressure", action="store_true", help="Separate UDP sender and server controls")
    args = parser.parse_args()
    if args.candidate and args.queue:
        parser.error("Use a separate APK for each experimental worker")
    if args.pressure and (args.tcp or not args.candidate):
        parser.error("Use --pressure only with a clean UDP candidate")
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        build(args.workers.resolve(), args.out.resolve(), Path(os.environ["ANDROID_HOME"]).resolve(),
              Path(tmp).resolve(), args.queue, args.candidate, args.tcp, args.pressure)
