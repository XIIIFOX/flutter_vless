"""Private Windows IPv6 downlink probes for the pinned tun2socks candidate.

Generate a build overlay without modifying the worker checkout or module cache.
Run offline controls with python3 -B tool/windows/runtime_udp_checkpoint.py --test SOURCE.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


MODULE = "github.com/xjasonlyu/tun2socks/v2"
WIREGUARD = "golang.zx2c4.com/wireguard/tun"
VERSION = "v0.0.0-20250521234502-f333402bd9cb"
WORKER = {
    "tunnel/udp.go": "5e495cba1261ed99d100abae356edbfa4971e077521e83ce2829327c98b143a3",
    "core/device/tun/tun_wireguard.go": "df29b1334fd728e62b6a38ce5b2bae46980bf1c5b65e81cfb3cf3d28fbec1acb",
    "core/device/tun/tun_wireguard_windows.go": "ddfa2f723e1598e4c91610027b5331775dde82131e46ff225ec35b1bdef1359f",
    "engine/parse_windows.go": "88afeb874dbc604d35c9c20bf2f48a1e810521215d0c4fc36767a659ed43825b",
}
NATIVE = {
    "checksum.go": "d3885f3b8e466bd41c3f1a86ad887ba6197cc87e885b302b260276db9fb2ebaa",
    "errors.go": "8b211d882ca35080c4510e4a4feba970f8fb582a472ae507704c92c7a69715fb",
    "tun.go": "95e9fdca76c363acd3c9a8c00d5dcc6df4e0c9d013199f1cf1642b92b52ac056",
    "tun_windows.go": "17bf249a5438f1850ec2aced69b5d1af745129d5194f161373420df19df6e199",
}
HELPER = Path(__file__).with_name("udp_checkpoint_windows.go.in")
STAGES = ("read", "written", "tun")
ERRORS = ("ring_overflow", "bad_checksum", "write_errors", "tun_errors")


def windows():
    return dict(os.environ, GOTOOLCHAIN="local", GOOS="windows", GOARCH="amd64", GOAMD64="v1",
                CGO_ENABLED="0", GOWORK="off", GOFLAGS="")


def checked(root, pins):
    files = {}
    for name, digest in pins.items():
        path = root / name
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        if path.resolve(strict=True) != path or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"Unexpected checkpoint source {name}")
        files[name] = raw.decode()
    return files


def once(text, anchor, replacement):
    if text.count(anchor) != 1:
        raise ValueError(f"Expected pinned source near {anchor!r}")
    return text.replace(anchor, replacement)


def overlay(source, target):
    source, target = Path(source).resolve(strict=True), Path(target).resolve(strict=True)
    if source == target or source in target.parents:
        raise ValueError("Checkpoints require a separate build directory")
    worker = checked(source, WORKER)
    # Only use go list to locate the exact Windows sources. Go prohibits
    # overlaying GOMODCACHE. Redirect the three Windows imports (including
    # the engine's static GUID setter) to a single private virtual package.
    meta = json.loads(subprocess.check_output(
        ["go", "list", "-mod=readonly", "-json", WIREGUARD], cwd=source, env=windows(), timeout=180))
    if (meta["ImportPath"] != WIREGUARD or meta["Module"]["Version"] != VERSION or
            "Replace" in meta["Module"] or set(meta["GoFiles"]) != NATIVE.keys() or meta.get("CgoFiles")):
        raise ValueError("Unexpected Wintun implementation")
    native = checked(Path(meta["Dir"]).resolve(strict=True), NATIVE)
    for name in WORKER:
        if name != "tunnel/udp.go":
            worker[name] = once(worker[name], f'"{WIREGUARD}"', f'"{MODULE}/internal/fixturewintun"')
    tx = worker["tunnel/udp.go"]
    tx = once(tx, "\tdefer buffer.Put(buf)", """\tdefer buffer.Put(buf)
	var client netip.AddrPort
	if pc, ok := src.(*symmetricNATPacketConn); ok && to == nil {
		client = buffer.CheckpointClient(pc.src, pc.dst)
	}""")
    tx = once(tx, '"net"', '"net"\n\t"net/netip"')
    tx = once(tx, "if _, err = dst.WriteTo(buf[:n], to); err != nil {", """if client.IsValid() {
			buffer.CheckpointRead(client, buf[:n])
		}
		written, err := dst.WriteTo(buf[:n], to)
		if client.IsValid() {
			buffer.CheckpointWritten(client, buf[:n], err == nil && written == n)
		}
		if err != nil {""")
    worker["tunnel/udp.go"] = tx
    lib = '"sync"\n\t"' + MODULE + '/buffer"'
    path = "core/device/tun/tun_wireguard.go"
    device = once(worker[path], '"sync"', lib)
    worker[path] = once(device, "return t.nt.Write(t.wBuffs, t.offset)", """n, err := t.nt.Write(t.wBuffs, t.offset)
	buffer.CheckpointTun(packet[t.offset:], err == nil && n == 1, false)
	return n, err""")
    driver = once(native["tun_windows.go"], '"sync"', lib)
    anchor = "case windows.ERROR_BUFFER_OVERFLOW:"
    native["tun_windows.go"] = once(driver, anchor, anchor + "\n\t\t\tbuffer.CheckpointTun(buf[offset:], false, true)")
    generated = {**worker, "buffer/fixture_checkpoint_windows.go": HELPER.read_text(encoding="utf-8")}
    generated.update({"internal/fixturewintun/" + name: code for name, code in native.items()})
    import runtime_udp_ring as ring
    mode = ring.requested()
    if mode:
        ring.instrument(generated, mode)
    files = {}
    for name, code in generated.items():
        virtual = source / name
        if name not in WORKER and (virtual.exists() or virtual.is_symlink()):
            raise ValueError("Unexpected checkpoint overlay collision")
        backing = target / ("checkpoint_" + virtual.name)
        with backing.open("xb") as stream:
            stream.write(code.encode())
        files[str(virtual)] = str(backing)
    return files


def validate(raw, pid, report):
    udp = report["udp"]
    sent = udp["sent"]
    fields = {"pid", "sent", *STAGES, *ERRORS}
    if "ring_mode" in report:
        fields.add("ring")
    if (set(raw) != fields or raw["pid"] != pid or raw["sent"] != sent
            or any(type(raw[k]) is not int or raw[k] < 0 for k in ("pid", "sent", *ERRORS))):
        raise ValueError("Wrong checkpoint owner or fields")
    previous = udp["origin"]["datagrams"]
    valid = type(previous) is int and 0 <= previous <= sent
    if not valid:
        previous = sent
    for name in STAGES:
        row = raw[name]
        counters = ("count", "missing", "gaps", "order_errors", "bad")
        if (set(row) != {"challenge", "calibrated", "first_gaps", *counters}
                or any(type(row[k]) is not int or row[k] < 0 for k in counters)
                or any(type(row[k]) is not bool for k in ("challenge", "calibrated"))):
            raise ValueError("Unexpected checkpoint counters")
        gaps = row["first_gaps"]
        if (not isinstance(gaps, list) or len(gaps) != min(8, row["gaps"])
                or any(not isinstance(g, list) or len(g) != 2 or any(type(n) is not int for n in g)
                       or not 0 <= g[0] <= g[1] < sent for g in gaps)
                or any(a[1] + 1 >= b[0] for a, b in zip(gaps, gaps[1:]))):
            raise ValueError("Unexpected checkpoint gap ranges")
        marked = sum(b-a+1 for a, b in gaps)
        valid &= (row["challenge"] and row["calibrated"] and not row["bad"] and not row["order_errors"]
                  and row["count"] <= previous and row["count"] + row["missing"] == sent
                  and (marked == row["missing"] if row["gaps"] <= 8 else marked + row["gaps"]-8 <= row["missing"]))
        previous = row["count"]
    valid &= udp["verified"] <= previous - raw["ring_overflow"]
    verified = valid and not any(raw[k] for k in ERRORS) and udp["planned"] == sent == previous == udp["verified"]
    if "ring_mode" in report:
        import runtime_udp_ring as ring
        verified &= ring.validate(raw["ring"], report["ring_mode"])
    return dict(raw, valid=valid, verified=verified)


def collect(folder, report):
    """Request a final snapshot after drain, while the original worker is still running."""
    udp = report["udp"]
    pids = {r["processes"]["tun2socks"]["pid"] for r in report["samples"]["udp"]}
    if (report["transport"] != "udp-ipv6" or len(pids) != 1 or udp["planned"] not in (180*4096, 3600*4096)
            or not 0 <= udp["sent"] <= udp["planned"]):
        raise ValueError("Expected one sustained IPv6 checkpoint worker")
    pid, = pids
    if type(pid) is not int or pid <= 0:
        raise ValueError("Invalid checkpoint PID")
    base = Path(folder) / f"udp-checkpoint-{pid}"
    if any(base.parent.glob(base.name + ".*")):
        raise ValueError("Stale checkpoint files")
    staging, request, final = (base.with_suffix(ext) for ext in (".new", ".request", ".json"))
    with staging.open("xb") as stream:
        stream.write(str(udp["sent"]).encode("ascii"))
    staging.rename(request)
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if final.is_file() and not final.is_symlink():
                if final.stat().st_size > 8192:
                    raise ValueError("Unexpected checkpoint size")
                return validate(json.loads(final.read_bytes()), pid, report)
            time.sleep(.05)
        raise TimeoutError("Missing final tun2socks checkpoint")
    finally:
        request.unlink(missing_ok=True)


GO_TEST = r"""
package buffer
import (
    "encoding/binary"
    "encoding/json"
    "net/netip"
    "os"
    "strconv"
    "testing"
    "time"
)

func frame(id uint32, client netip.AddrPort) []byte {
    p := make([]byte,1328)
    p[0],p[6],p[7] = 0x60,17,64
    binary.BigEndian.PutUint16(p[4:],1288)
    copy(p[8:],probeOrigin.Addr().AsSlice())
    copy(p[24:],client.Addr().AsSlice())
    binary.BigEndian.PutUint16(p[40:],45678)
    binary.BigEndian.PutUint16(p[42:],client.Port())
    binary.BigEndian.PutUint16(p[44:],1288)
    binary.BigEndian.PutUint32(p[48:],id)
    copy(p[52:],"0123456789abcdef")
    for i:=20;i<1280;i++ { p[48+i]=byte(int(id&255)+31*i) }
    // Independent one’s-complement construction including the pseudo-header.
    sum := uint32(17+1288)
    for i:=8;i<len(p);i+=2 {
        sum += uint32(p[i])<<8 | uint32(p[i+1])
        sum = (sum & 65535) + (sum>>16)
    }
    value := ^uint16(sum)
    if value==0 {value=65535}
    binary.BigEndian.PutUint16(p[46:],value)
    return p
}

func TestCheckpoint(t *testing.T) {
    client:=CheckpointClient("[fd00:198:18::2]:50000",probeOrigin.String())
    if !client.IsValid() || CheckpointClient(client.String(),"[2001:db8:85::7]:45679").IsValid() ||
       CheckpointClient("[2001:db8::8]:50000",probeOrigin.String()).IsValid() { t.Fatal("wrong flow") }
    for i:=uint32(0);i<256;i++ {
        p:=frame(i,client)
        if !fixtureBody(p[48:]) || !udpChecksumOK(p) {t.Fatal("payload",i)}
        p[46],p[47]=0,0
        if udpChecksumOK(p) {t.Fatal("zero checksum")}
    }
    for _,id:=range []uint32{probeChallenge,probeCalibrate,0,1,3,4,5} {
        p:=frame(id,client)
        CheckpointRead(client,p[48:])
        if id==3 {continue}
        CheckpointWritten(client,p[48:],true)
        if id==4 {continue}
        if id==5 {CheckpointTun(p,false,true)}
        CheckpointTun(p,true,false)
    }
    // Same packet on another endpoint or port cannot affect this trial.
    wrong:=netip.MustParseAddrPort("[fd00:198:18::2]:50001")
    p:=frame(6,wrong)
    CheckpointRead(wrong,p[48:])
    CheckpointTun(p,true,false)
    p=frame(6,client)
    p[41]++
    CheckpointTun(p,true,false)
    summary:=probe.snapshot(7)
    if summary.Read.Count!=5 || summary.Read.Missing!=2 || summary.Written.Count!=4 ||
       summary.Tun.Count!=3 || summary.Tun.Gaps!=2 || summary.Tun.FirstGaps[0]!=[2]uint32{2,4} ||
       summary.Tun.FirstGaps[1]!=[2]uint32{6,6} || summary.RingOverflow!=1 ||
       summary.BadChecksum!=0 || !summary.Tun.Calibrated {t.Fatalf("bad stages %+v",summary)}
    p=frame(6,client)
    p[46]^=1
    CheckpointTun(p,true,false)
    p[52]^=1
    CheckpointRead(client,p[48:])
    if r:=probe.snapshot(7); r.Read.Bad!=1 || r.BadChecksum!=1 || r.Tun.Count!=4 {t.Fatal("marker/checksum")}
    var st checkpointStage
    st.observe(probeChallenge); st.observe(probeCalibrate)
    for i:=uint32(1);i<24;i+=2 {st.observe(i)}
    st.observe(23)
    if st.Gaps!=12 || len(st.FirstGaps)!=8 || st.Order!=1 {t.Fatal("gap bound")}
    base:="udp-checkpoint-"+strconv.Itoa(os.Getpid())
    if err:=os.WriteFile(base+".request",[]byte("7"),0600);err!=nil {t.Fatal(err)}
    for until:=time.Now().Add(4*time.Second);time.Now().Before(until); {
        if raw,err:=os.ReadFile(base+".json");err==nil {
            var result checkpointReport
            if json.Unmarshal(raw,&result)!=nil || result.PID!=os.Getpid() || result.Sent!=7 ||
               result.Read.Bad!=1 || result.BadChecksum!=1 {t.Fatal("bad final receipt")}
            return
        }
        time.Sleep(20*time.Millisecond)
    }
    t.Fatal("no final snapshot")
}
"""


def test(source):
    """Small socket-free marker tests followed by the real adaptive overlay build."""
    from runtime_udp_copy_ab import FLAGS, receive_buffer
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp).resolve()
        # Build the same pure-Go helper for the host, without touching Wintun.
        (target / "probe.go").write_bytes(HELPER.read_bytes())
        (target / "probe_test.go").write_text(GO_TEST, encoding="utf-8")
        host = dict(os.environ, GOWORK="off", GOTOOLCHAIN="local", GOFLAGS="")
        for key in ("GOOS", "GOARCH"):
            host.pop(key, None)
        subprocess.run(["go", "test", "-count=1", "probe.go", "probe_test.go"],
                       cwd=target, env=host, check=True, timeout=180)
        for n in (180*4096, 3600*4096):
            report = dict(udp=dict(planned=n, sent=n, verified=n, origin=dict(datagrams=n)))
            row = dict(challenge=True, calibrated=True, count=n, missing=0, gaps=0,
                       first_gaps=[], order_errors=0, bad=0)
            raw = dict(pid=4, sent=n, **dict.fromkeys(ERRORS, 0), **{key: dict(row) for key in STAGES})
            if not validate(raw, 4, report)["verified"]:
                raise AssertionError("Rejected valid transfer")
            report["udp"]["verified"] -= 507
            start = 10213013 if n > 10213519 else 13013
            raw["tun"].update(count=n-507, missing=507, gaps=1, first_gaps=[[start, start+506]])
            result = validate(raw, 4, report)
            if not result["valid"] or result["verified"]:
                raise AssertionError("Dropped stage evidence")
            raw["tun"]["first_gaps"][0][1] -= 1
            if validate(raw, 4, report)["valid"]:
                raise AssertionError("Bad range accepted")

        source = source.resolve(strict=True)
        files = overlay(source, target)
        socks = source / "proxy/socks5.go"
        decoder = target / "socks5.go"
        decoder.write_bytes(receive_buffer(socks.read_bytes(), adaptive=True))
        helper = target / "fixture_adaptive_windows.go"
        helper.write_bytes(HELPER.with_name("udp_adaptive_fixture_windows.go.in").read_bytes())
        files.update({str(socks): str(decoder), str(socks.with_name(helper.name)): str(helper)})
        mapping = target / "overlay.json"
        mapping.write_text(json.dumps({"Replace": files}), encoding="utf-8")
        subprocess.run(["go", "build", *FLAGS, "-overlay", str(mapping), "-o", str(target / "test.exe"), "."],
                       cwd=source, env=windows(), check=True, timeout=300)
        checked(source, WORKER)
        print("Checkpoint controls and Windows adaptive worker cross-build passed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--test", type=Path, required=True, metavar="SOURCE")
    test(cli.parse_args().test)
