"""Loopback tests of the exact macOS C generated for Xray. No SDK or device.

python3 -B tool/fixtures/intel_attribution/test_channel_xray.py            # ASan + UBSan
python3 -B tool/fixtures/intel_attribution/test_channel_xray.py --thread   # TSan
python3 -B tool/fixtures/intel_attribution/test_channel_xray.py --go       # also cgo -race
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from build_channel_xray import FIXTURES, mac_bridge, ring


DRIVER = """
package socks
/*
#include <unistd.h>
int go_bind(int);
void go_wait(void);
void go_take(unsigned, int);
void go_retire(void);
*/
import "C"

func bind(c int) int { return int(C.go_bind(C.int(c))) }
func wait() { C.go_wait() }
func take(n, mode int) { C.go_take(C.uint(n), C.int(mode)) }
func retire() { C.go_retire() }
"""

GO_TEST = """
package socks
import (
    "encoding/binary"
    "errors"
    "net"
    "os"
    "syscall"
    "testing"
)

func TestCloseLock(t *testing.T) {
    const native, local = 1, 2
    for _, trial := range []struct{ mode int; action string }{
        {2,"mode2"}, {3,"timeout"}, {3,"close"}, {3,"resume"},
        {4,"timeout"}, {4,"close"}, {4,"resume"},
    } {
        mode, action := trial.mode, trial.action
        t.Run(string('0'+rune(mode))+"/"+action, func(t *testing.T) {
            controlled := 0
            if action == "close" || action == "resume" { controlled = 1 }
            SetProbeQueue(mode)
            before := ProbeWaitMetrics()
            over := ProbeOverflow()
            fd := bind(controlled)
            defer retire()
            copyfd, err := syscall.Dup(fd)
            if err != nil { t.Fatal(err) }
            f := os.NewFile(uintptr(copyfd), "sender")
            pc, err := net.FilePacketConn(f)
            f.Close()
            if err != nil { t.Fatal(err) }
            defer pc.Close()
            ch := new(probeChannel)
            ch.register(uintptr(fd))
            defer ch.close()
            send := func(seq int) error {
                var b [8]byte
                binary.LittleEndian.PutUint32(b[:], 7)
                binary.LittleEndian.PutUint32(b[4:], uint32(seq))
                n, err := ch.reply(pc.(*net.UDPConn), b[:])
                if err == nil && n != len(b) { panic("short write") }
                return err
            }
            for i := 0; i <= 257; i++ {
                if err := send(i); err != nil { t.Fatal(err) }
                if i < 2 { take(i, native) }
            }
            first, second := make(chan error, 1), make(chan error, 1)
            go func() { first <- send(258) }()
            next := 2
            if controlled != 0 {
                wait()
                if !ch.mu.TryLock() { t.Fatal("close lock held in wait") }
                ch.mu.Unlock()
                if ch.send.TryLock() { t.Fatal("wire order lock missing") }
                go func() { second <- send(259) }()
                if action == "close" {
                    ch.close()
                } else {
                    slots := 1
                    if mode == 4 { slots = 32 }
                    for ; next < 2+slots; next++ { take(next, local) }
                }
            }
            err = <-first
            if action == "close" {
                if !errors.Is(err, net.ErrClosed) || !errors.Is(<-second, net.ErrClosed) {
                    t.Fatal("late write after close")
                }
            } else {
                if err != nil { t.Fatal(err) }
                if controlled != 0 {
                    if err := <-second; err != nil { t.Fatal(err) }
                } else if err := send(259); err != nil { t.Fatal(err) }
            }
            for ; next <= 257; next++ { take(next, local) }
            if action != "close" {
                if action == "resume" { take(258, local) } else { take(258, native) }
                if mode == 4 && action == "resume" {
                    take(259, local)
                } else {
                    take(259, native)
                    over++
                }
            }
            after := ProbeWaitMetrics()
            if ProbeOverflow() != over { t.Fatal("incorrect overflow count") }
            if action == "mode2" {
                if before != after { t.Fatal("mode 2 waited") }
            } else {
                wanted := map[string]int{"resume":1, "timeout":2, "close":3}[action]
                before[0]++
                before[wanted]++
                for i := 0; i < 4; i++ {
                    if before[i] != after[i] { t.Fatalf("wrong wait result: %v != %v", before, after) }
                }
                if before[7] + 1 != after[7] { t.Fatal("wrong retry count") }
                if action == "timeout" { before[6]++ }
                if after[6] != before[6] { t.Fatal("wrong deadline status") }
                if after[4] <= before[4] || after[5] > after[4] { t.Fatal("bad elapsed wait") }
            }
        })
    }
}
"""


def check_go(folder):
    sys.path.insert(0, str(FIXTURES))
    import channels_sdk
    formatted = subprocess.check_output(["gofmt"], input=channels_sdk.BRIDGE, text=True)
    shutil.copyfile(Path(__file__).with_suffix(".c"), folder / "test_channel_xray.c")
    root = folder / "socks"
    root.mkdir()
    (root / "go.mod").write_text("module local.test/socks\n\ngo 1.22\n")
    (root / "driver.c").write_text('#define GO_LOCK_TEST\n#include "../test_channel_xray.c"\n')
    (root / "driver.go").write_text(DRIVER)
    (root / "fixture_channels_darwin.go").write_text(mac_bridge(formatted))
    (root / "fixture_test.go").write_text(GO_TEST)
    subprocess.run(["go", "test", "-race", "-v", "-timeout=45s", "."], cwd=root,
                   check=True, timeout=180, env=dict(os.environ, GOWORK="off", GOTOOLCHAIN="local",
                                                   GOMAXPROCS="2", GOPROXY="off", CGO_ENABLED="1"))


def check(thread, go=False):
    sanitizer = "thread" if thread else "address,undefined"
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        # Keep the borrowed fixture and its quoted include in the same private
        # directory, so the C source under test is always the generated one.
        registry = folder / "udp_channels.c"
        ring(registry)
        shutil.copyfile(FIXTURES / "udp_channels_test.c.in", folder / "base_channel_test.h")
        print("macOS channel registry", hashlib.sha256(registry.read_bytes()).hexdigest(), sanitizer, flush=True)
        executable = folder / "test_channels"
        subprocess.run(["clang", "-O1", "-g", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-fno-omit-frame-pointer", "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all",
                        "-pthread", "-I", folder, Path(__file__).with_suffix(".c").resolve(), "-o", executable],
                       cwd=folder, check=True, timeout=90)
        for mode in ("0", "1", "2", "3", "4"):
            subprocess.run([executable, mode], cwd=folder, check=True, timeout=90)
        if go:
            check_go(folder)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--thread", action="store_true")
    cli.add_argument("--go", action="store_true")
    args = cli.parse_args()
    check(args.thread, args.go)
