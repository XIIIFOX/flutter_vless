"""Bound Windows Wintun backpressure and correct TCP loss ordering."""
import argparse
from pathlib import Path
import shutil
import subprocess
import zipfile

import build as base
import trace as diagnostic

GO = "go1.27.5"
HERE = Path(__file__).resolve().parent
QUEUE = 4096
SESSION = "wt.StartSession(0x1000000) // Ring capacity, 16 MiB"
DEFAULT = "defaultOutQueueLen = 1 << 10"
ALLOCATE = "packet, err := tun.session.AllocateSendPacket(packetSize)"
DROP = "continue // Dropping when ring is full."
RACK = "vendor/gvisor.dev/gvisor/pkg/tcpip/transport/tcp/rack.go"
RACK_SHA256 = "f6d2ae8d6d2c2d4f16bc65a3be501f82138cda4f74de290f193585bfe05d7721"


def replace(text, old, new):
    base.check(text.count(old) == 1, "Changed pressure boundary: " + old)
    return text.replace(old, new)


def guard(text):
    # Slow TCP receives can pin the oldest Wintun buffer while a second
    # TCP download and unrelated UDP keep consuming the same ring.
    text = replace(text, "wt.StartSession(0x800000) // Ring capacity, 8 MiB", SESSION)
    # Once Close has signalled the reader, take exclusive ownership before
    # ending the session. A pending queue drain can enter Write again while
    # a WaitGroup.Wait is still returning from the previous call.
    text = replace(text, "running   sync.WaitGroup", "running   sync.RWMutex")
    text = replace(text, "tun.running.Wait()", """tun.running.Lock()
		defer tun.running.Unlock()""")
    enter = "tun.running.Add(1)\n\tdefer tun.running.Done()"
    base.check(text.count(enter) == 3, "Changed NativeTun.Read, Write or LUID")
    text = text.replace(enter, "tun.running.RLock()\n\tdefer tun.running.RUnlock()")
    # NativeTun.Write has a single writer. tun2socks also serializes calls
    # with TUN.wMutex. Close signals the atomic close flag independently.
    text = replace(text, "type NativeTun struct {", """type NativeTun struct {
	fvWaitStart  time.Time // writer-owned, used only while fvRearmBytes > 0
	fvRearmBytes int""")
    text = replace(text, ALLOCATE, ALLOCATE + """
		if err == windows.ERROR_BUFFER_OVERFLOW {
			packet, err = tun.fvWaitForSpace(packetSize)
		}""")
    text = replace(text, "tun.session.SendPacket(packet)", """tun.session.SendPacket(packet)
			if tun.fvRearmBytes > 0 {
				tun.fvRearmBytes = max(0, tun.fvRearmBytes-packetSize)
			}""")
    text = replace(text, DROP, "return i, err")
    return text + "\n" + (HERE / "wait.go.in").read_bytes().decode().replace("\r\n", "\n")


def queue(text):
    # Room for 0.65 s at 1.5 * 4096 packets/s plus a burst. Elements are
    # references. No up-front payload buffers and no extra copies.
    return replace(text, DEFAULT, "defaultOutQueueLen = " + str(QUEUE))


def run_tests(src, original, patched, env):
    tests = src.parent / "write_test.go"
    control = src.parent / "control_test.go"

    def code(text, method):
        start = "func (tun *NativeTun) " + method + "("
        base.check(text.count(start) == 1, "Changed NativeTun." + method)
        lo = text.index(start)
        return text[lo:text.index("\n}", lo) + 2] + "\n"

    def methods(text):
        return "\n" + code(text, "Write") + "\n" + code(text, "Close")

    fixture = (HERE / "wait_test.go.in").read_bytes().decode().replace("\r\n", "\n")
    control.write_bytes((replace(fixture, "sync.RWMutex", "sync.WaitGroup") + methods(original)).encode())
    command = ["go", "test", "-count=1", "-timeout=15s", "-v"]
    old = subprocess.run([*command, "-run=^TestFVNativeWrite$/^brief$", str(control)],
                         cwd=src, env=env, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=360)
    base.check(old.returncode == 1 and "n=2 err=<nil> attempts=2 allocated=0 sent=0" in old.stdout
               and "--- FAIL: TestFVNativeWrite/brief " in old.stdout, "Missing baseline silent overflow")
    slow = patched[patched.index("// fvWaitForSpace"):]
    tests.write_bytes((fixture + methods(patched) + "\n" + slow).encode())
    passed = base.run([*command, str(tests)], src, env)
    base.check(all("--- PASS: TestFV" + name + " " in passed for name in
                   ("NativeWrite", "OverflowEpisode", "SmallFirst", "SmallProgress", "CloseBacklog"))
               and passed.count("--- PASS: TestFVNativeWrite/") == 12, "Missing native write test")
    print("Reproduced silent overflow. Checked bounded allocation, packet count, shutdown and errors.", flush=True)


def overlays(src, env):
    work = src.parent
    wg, io = diagnostic.WG, diagnostic.IO
    original = (src / wg).read_bytes().decode()
    patched = guard(original)
    run_tests(src, original, patched, env)
    files = {base.SOURCE: "../socks5.go"}
    for path, data in ((wg, patched), (io, queue((src / io).read_bytes().decode()))):
        files[path] = "../guard-" + Path(path).name
        (src / files[path]).write_bytes(data.encode())
    base.write_json(work / "guard.json", {"Replace": files})
    return files


def rack_overlay(src, env, files):
    """Keep the original vendor tree intact and prove the exact preimage fails."""
    work = src.parent
    base.check(base.sha(src / RACK) == RACK_SHA256, "Unexpected gVisor RACK source")
    # RFC 8985 §7.2 step 5 compares the last delivery *against* the candidate.
    # Step 2 uses the reverse order when advancing the most recent delivery.
    # Do not change the tie break at that second site.
    before = ("seg.xmitTime.Before(rc.XmitTime) || "
              "(seg.xmitTime == rc.XmitTime && rc.EndSequence.LessThan(endSeq))")
    after = before.replace("rc.EndSequence.LessThan(endSeq)", "endSeq.LessThan(rc.EndSequence)")
    patched = replace((src / RACK).read_text(encoding="utf-8"), before, after)
    # A clock may still read zero for the first flight. The sequence
    # preceding the first payload then has to be in this connection's space.
    patched = replace(patched, "rc.FACK = iss", "rc.FACK = iss\n\trc.EndSequence = iss")
    (work / "rack.go").write_bytes(patched.encode())
    fixture = (HERE / "rack_test.go.in").read_bytes()
    (work / "rack_test.go").write_bytes(fixture)
    test = {RACK.replace("rack.go", "fv_rack_test.go"): "../rack_test.go"}
    command = ["go", "test", "-mod=vendor", "-vet=off", "-count=1", "-v",
               "-run=^TestFVRACKOrdering$", "-overlay=../rack-test.json",
               "gvisor.dev/gvisor/pkg/tcpip/transport/tcp"]
    base.write_json(work / "rack-test.json", {"Replace": test})
    old = subprocess.run(command, cwd=src, env=env, text=True, timeout=360,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    failed = [line.strip().split()[2] for line in old.stdout.splitlines()
              if "--- FAIL: TestFVRACKOrdering/" in line]
    base.check(old.returncode == 1 and len(failed) == 5 and set(failed) == {
        "TestFVRACKOrdering/same_ts_" + side + "_ack" + suffix
        for side in ("above", "below") for suffix in ("", "_wrap")
    } | {"TestFVRACKOrdering/first_tick"}, "Missing unmodified RACK failure: " + old.stdout[-1000:])
    files[RACK] = "../rack.go"
    base.write_json(work / "rack-test.json", {"Replace": {**test, RACK: files[RACK]}})
    fixed = base.run(command, src, env)
    base.check(fixed.count("--- PASS: TestFVRACKOrdering/") == 8, "Incomplete RACK controls")
    base.check(base.sha(src / RACK) == RACK_SHA256, "Vendor source changed")
    base.write_json(work / "guard.json", {"Replace": files})
    print("RACK: reproduced five sequence-order errors, passed eight controls.", flush=True)
    folder = src / "fv-rack-transfer"
    folder.mkdir()
    shutil.copyfile(HERE / "rack_transfer_test.go.in", folder / "rack_transfer_test.go")
    transfer = base.run(["go", "test", "-mod=vendor", "-overlay=../guard.json",
                         "-count=1", "-timeout=40s", "-v",
                         "-run=^TestFVArtificialClockTransfer$", "./fv-rack-transfer"], src, env)
    base.check(transfer.count("verified=7500000 ") == 2 and all(
        f"--- PASS: TestFVArtificialClockTransfer/{clock} " in transfer
        for clock in ("native", "coarse")), "Incomplete RACK transfer checks: " + transfer[-1500:])
    for line in transfer.splitlines():
        if "verified=" in line or "FV_RACK_CLOCK" in line:
            print(line.strip(), flush=True)


def package_worker(src, output, env):
    """Include the upstream notices corresponding to this specific executable."""
    worker = output / "tun2socks.exe"
    info = base.run(["go", "version", "-m", str(worker)], src, env)
    deps = [line.split()[1:3] for line in info.splitlines() if line.startswith("\tdep\t")]
    base.check(len(deps) == 22 and len(set(n for n, _ in deps)) == len(deps),
               "Review changed worker dependencies")
    go_root = Path(base.run(["go", "env", "GOROOT"], src, env).strip())
    sections = [
        "flutter_vless Windows x64 helper built from tun2socks v2.6.0.\n"
        "Changes to tun2socks and the WireGuard Go adapter bound SOCKS reads, "
        "increase packet queue capacity, retry transient Wintun allocation "
        "failures and synchronize session shutdown.\n"
    ]
    for name, folder in [(base.MODULE + " " + base.VERSION, src), (GO, go_root)] + [
            (n + " " + v, src / "vendor" / n) for n, v in sorted(deps)]:
        base.check(folder in (src, go_root) or folder.resolve().is_relative_to((src / "vendor").resolve()),
                   "Invalid module path")
        files = [folder / f for f in ("LICENSE", "LICENSE.txt", "COPYING", "NOTICE", "PATENTS")
                 if (folder / f).is_file()]
        base.check(files and files[0].name in ("LICENSE", "LICENSE.txt", "COPYING"),
                   "Missing upstream license for " + name)
        for path in files:
            sections.extend((f"\n--- {name} / {path.name} ---\n\n",
                             path.read_bytes().decode("utf-8").replace("\r\n", "\n"), "\n"))
    license_path = output / "LICENSE.tun2socks"
    license_path.write_bytes("".join(sections).encode())
    archive = output / "tun2socks-windows-amd64.zip"
    with zipfile.ZipFile(archive, "x") as dest:
        for path in (worker, license_path):
            entry = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            dest.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(archive) as check:
        base.check(check.namelist() == [worker.name, license_path.name] and all(
            check.read(p.name) == p.read_bytes() for p in (worker, license_path)), "Invalid worker archive")
    return dict(archive_sha256=base.sha(archive), notices_sha256=base.sha(license_path))


def verify_bundle(archive, output):
    # Different zlib builds can produce different DEFLATE streams. The
    # installer pins the shipped ZIP itself. Check both of its uncompressed
    # files against the independent build on this host.
    with zipfile.ZipFile(archive) as check:
        names = ["tun2socks.exe", "LICENSE.tun2socks"]
        base.check(check.namelist() == names, "Unexpected files in setup bundle")
        for name in names:
            data = (output / name).read_bytes()
            base.check(check.getinfo(name).file_size == len(data) and check.read(name) == data,
                       "Setup bundle differs from the local build: " + name)


def produce(output, verify=None):
    output = output.absolute()
    with base.workspace(output, GO, vendor=True) as (src, env, _):
        work = src.parent
        diagnostic.check_source(src)
        files = overlays(src, env)
        rack_overlay(src, env, files)
        applied = {key: base.sha(src / path) for key, path in files.items()}
        tests = base.run(["go", "test", "-mod=vendor", "-vet=off", "-overlay=../candidate-test.json",
                          "-count=1", "-v", "-run=^TestFVRead", "./proxy"], src, env)
        for name in ("Boundary", "Alternating"):
            base.check("--- PASS: TestFVRead" + name + " " in tests, "Missing read test")
        worker = work / "tun2socks.exe"
        base.compile_worker(src, env, worker, [*diagnostic.FLAGS, "-overlay=../guard.json"], GO)
        diagnostic.check_source(src)
        base.run(["go", "mod", "verify"], src, env)
        base.check(applied == {k: base.sha(src / p) for k, p in files.items()}, "Changed overlay")
        manifest = dict(success=True, published=False, module=base.MODULE, go_version=GO,
                        source_version=base.VERSION, source_commit=base.COMMIT, module_sum=base.SUM,
                        go_mod_sum=base.MOD_SUM, pins={**diagnostic.PINS, RACK: RACK_SHA256}, overlays=applied,
                        flags=diagnostic.FLAGS, ring_bytes=16 << 20, queue_slots=QUEUE, sha256=base.sha(worker))
        output.mkdir(parents=True)
        shutil.copyfile(worker, output / worker.name)
        base.check(base.sha(output / worker.name) == manifest["sha256"], "Copied image mismatch")
        manifest.update(package_worker(src, output, env))
        if verify is not None:
            verify_bundle(verify, output)
            manifest["setup_archive_sha256"] = base.sha(verify)
        base.write_json(output / "manifest.json", manifest)
        print("Windows amd64 bounded Wintun worker SHA-256", manifest["sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-bundle", type=Path, help="Compare setup files with a fresh build")
    args = parser.parse_args()
    produce(args.output, args.verify_bundle)
