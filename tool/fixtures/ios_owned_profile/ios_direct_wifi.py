#!/usr/bin/env python3
"""Separate, explicitly authorized 30-second iPhone Wi-Fi control."""
import argparse
from http.server import HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import tempfile
import threading
import time

from ios_owned_traffic import Origin, PHASES, check_underlay, private_json, write_json_new

DIRECT_PHASE_ID = 3
DIRECT_SECONDS = 30


class OnePhoneHTTPServer(HTTPServer):
    def __init__(self, host, port, client, bearer, stopping, receipt):
        self.client = client
        self.phases = {"direct"}
        self.completed = set()
        self.authorization = "Bearer " + bearer
        self.stopping = stopping
        self.receipt = receipt
        super().__init__((host, port), Origin)
        self.timeout = 0.3

    def verify_request(self, _request, client_address):
        return client_address[0] == self.client

    def handle_error(self, *_):
        self.receipt({"origin_request_error": 1})


def prepare(args):
    phone = private_json(args.vless_state / "phone-input.json")
    client = private_json(args.vless_state / "underlay.json")["client"]
    check_underlay(phone["host"], client)
    if not 49152 <= args.port <= 65535 or args.port == phone["port"]:
        raise ValueError("Choose a distinct unprivileged ephemeral-range port, 49152–65535")
    args.state_dir.mkdir(mode=0o700)
    write_json_new(args.state_dir / "phone-direct-input.json",
                   {"host": phone["host"], "port": args.port, "bearer": secrets.token_hex(32)})
    write_json_new(args.state_dir / "underlay.json", {"client": client})
    print("prepared_private_phone_direct_input=1", flush=True)


def serve(args):
    if (args.state_dir.is_symlink() or not args.state_dir.is_dir() or args.state_dir.stat().st_uid != os.getuid()
            or stat.S_IMODE(args.state_dir.stat().st_mode) != 0o700):
        raise ValueError("Expected a dedicated owned 0700 direct state directory")
    phone = private_json(args.state_dir / "phone-direct-input.json")
    client = private_json(args.state_dir / "underlay.json")["client"]
    check_underlay(phone["host"], client)
    if (type(phone["port"]) is not int or not 49152 <= phone["port"] <= 65535 or
            not re.fullmatch(r"[a-f0-9]{64}", phone["bearer"])):
        raise ValueError("Invalid private direct fixture input")

    PHASES["direct"] = (DIRECT_PHASE_ID, DIRECT_SECONDS)
    stopping = threading.Event()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signal_number, lambda *_: stopping.set())

    run_directory = Path(tempfile.mkdtemp(prefix="direct-", dir=args.state_dir))
    receipts_path = run_directory / "receipts.jsonl"
    with receipts_path.open("x", encoding="utf-8", buffering=1) as receipt_file:
        def receipt(row):
            receipt_file.write(json.dumps(row, separators=(",", ":")) + "\n")

        with OnePhoneHTTPServer(phone["host"], phone["port"], client, phone["bearer"], stopping, receipt) as origin:
            receipt({"peer_ready": 1})
            print(f"receipts={run_directory.name}/{receipts_path.name}", flush=True)
            print("owned_direct_ready=1", flush=True)
            deadline = time.monotonic() + 180
            timer = threading.Timer(180, stopping.set)
            timer.daemon = True
            timer.start()
            try:
                while not stopping.is_set() and time.monotonic() < deadline:
                    origin.handle_request()
                    if origin.phases == origin.completed:
                        break
                if origin.phases != origin.completed:
                    raise RuntimeError("The direct iPhone traffic control did not complete")
            finally:
                timer.cancel()
                stopping.set()
                receipt({"fixture_stopped": 1})


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    setup = modes.add_parser("prepare", help="Reuse verified LAN addresses and generate a separate direct secret")
    setup.add_argument("--vless-state", required=True, type=Path)
    setup.add_argument("--state-dir", required=True, type=Path)
    setup.add_argument("--port", type=int, default=54828)
    setup.set_defaults(action_callback=prepare)
    run = modes.add_parser("serve", help="Bind only to Mac en0 and admit only the verified iPhone IP")
    run.add_argument("--state-dir", required=True, type=Path)
    run.add_argument("--confirm-network", required=True, action="store_true")
    run.set_defaults(action_callback=serve)
    options = parser.parse_args()
    options.action_callback(options)


if __name__ == "__main__":
    main()
