"""Rebuild just the isolated Android loopback Xray client from a verified routing preview."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
CORE = "676eaf66f8f05d4d558ee7a74b4736623d3feeb9"
TAGS = ["flutter_vless_vpn_routing_cli", "flutter_vless_vpn_routing", "flutter_vless_managed_service_lifetimes"]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def tree(path):
    entries = sorted(path.rglob("*"))
    if path.is_symlink() or not path.is_dir() or any(p.is_symlink() for p in entries):
        raise ValueError("Fresh routing source copies required")
    return {str(p.relative_to(path)): digest(p) for p in entries if p.is_file()}


def build(receipt, out, ndk):
    state = json.loads(receipt.read_bytes())
    base = receipt.parent / "arm64-v8a/libxray.so"
    if not (all(state[k] is True for k in ("success", "module_cache_source_unchanged", "copies_unchanged"))
            and state["core_commit"] == CORE and state["selected_abis"] == ["arm64-v8a"]
            and state["routing_tags"] == TAGS and state["protection_overlay"] == "ordinary H/P/D"
            and not base.is_symlink() and digest(base) == state["artifacts_sha256"]["arm64-v8a/libxray.so"]):
        raise ValueError("Expected pinned ARM64 routing preview")
    before = [Path(state[k+"_replacement"]) for k in ("core", "mobile")]
    expected = [state[k+"_copy_sha256"] for k in ("core", "mobile")]
    if list(map(tree, before)) != expected or any(source in out.resolve().parents for source in before):
        raise ValueError("Changed routing preview or overlapping output")
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as directory:
        core, mobile = [Path(directory).resolve()/name for name in ("Core", "mobile")]
        for src, dst in zip(before, (core, mobile)):
            shutil.copytree(src, dst)
        env = dict(os.environ, GOTOOLCHAIN="local", GOWORK="off", GOFLAGS="", GOPROXY="off")
        for cwd, package, replacement in ((core, "github.com/EbrahimTahernejad/xray-mobile", mobile),
                                           (mobile, "github.com/xtls/xray-core", core)):
            # -trimpath alone retains absolute local replacements in the build info.
            subprocess.run(["go", "mod", "edit", f"-replace={package}=../{replacement.name}"],
                           cwd=cwd, env=env, check=True, timeout=30)
        subprocess.run([sys.executable, "-B", HERE/"apply.py", core], check=True, env=env, timeout=60)
        toolchain = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
        cc = ndk.resolve()/"toolchains/llvm/prebuilt"/toolchain/"bin/aarch64-linux-android21-clang"
        env.update(GOOS="android", GOARCH="arm64", GOARM="", CGO_ENABLED="1", CC=str(cc), CXX=str(cc)+"++",
                   LDFLAGS="-Wl,-z,max-page-size=16384")
        artifact = out.resolve()/"libxrayfin.so"
        subprocess.run(["go", "build", "-mod=readonly", "-tags="+",".join(TAGS), "-trimpath",
                        "-buildvcs=false", "-gcflags", "all=-l=4", "-ldflags",
                        "-X github.com/xtls/xray-core/core.build=v26.11.9 -s -w -buildid= "
                        "-checklinkname=0 -linkmode=external -extldflags="+env["LDFLAGS"],
                        "-buildmode=pie", "-o", artifact, "./main"],
                       env=env, cwd=core, check=True, timeout=600)
        if list(map(tree, before)) != expected:
            raise ValueError("Original preview tree changed")
        print("Client baseline", digest(base))
        print("Client diagnostic", digest(artifact))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("receipt", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--ndk", type=Path, default=os.environ.get("ANDROID_NDK_HOME"))
    args = cli.parse_args()
    if not args.ndk:
        cli.error("--ndk or ANDROID_NDK_HOME is required")
    build(args.receipt, args.out, args.ndk)
