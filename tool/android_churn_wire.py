"""Count only control flags at the dedicated runner's loopback VLESS peer."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time


class PeerWire:
    def __init__(self, port, output):
        self.port = port
        self.output = output
        self.current = {}
        self.flows = []
        self.ready = threading.Event()
        self.drops = None
        self.capture_pid = None
        self.realtime_to_monotonic = time.monotonic() - time.time()

    def record(self, line):
        match = re.search(rb'(\d+\.\d+)\s+IP\s+127\.0\.0\.1\.(\d+) > 127\.0\.0\.1\.(\d+): Flags \[([^]]+)\]', line)
        if not match:
            return
        t = round((float(match[1]) + self.realtime_to_monotonic)*1000)
        src, dst = int(match[2]), int(match[3])
        if self.port not in (src, dst):
            return
        client = dst == self.port
        ephemeral = src if client else dst
        row = self.current.get(ephemeral)
        flags = match[4]
        if client and flags == b'S' and (row is None or 'fin_ms' in row or 'reset_ms' in row):
            row = self.current[ephemeral] = {'syn_ms':t}
            self.flows.append(row)
        if row is not None:
            if not client and b'S' in flags and b'.' in flags: row.setdefault('syn_ack_ms', t)
            if b'F' in flags: row.setdefault('fin_ms', t)
            if b'R' in flags: row.setdefault('reset_ms', t)

    def __enter__(self):
        if (os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'
                or os.environ.get('RUNNER_OS') != 'Linux' or not 1024 <= self.port <= 65535):
            raise ValueError('Peer wire counts require an owned Linux runner and fixture port')
        import pwd  # Linux runner only; flag parsing also runs on Windows.

        tcpdump = shutil.which('tcpdump') or '/usr/bin/tcpdump'
        self.process = subprocess.Popen(['sudo','-n','sh','-c','echo capture-pid=$$ >&2; exec "$@"','churn-peer',
            tcpdump,'-Z',pwd.getpwuid(os.getuid()).pw_name,'-nn','-tt','-l','--immediate-mode','-s','96','-i','lo',
            f'ip and src host 127.0.0.1 and dst host 127.0.0.1 and tcp port {self.port} and (tcp[tcpflags] & (tcp-syn|tcp-fin|tcp-rst) != 0)'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        def consume():
            for line in self.process.stdout:
                self.record(line)
        def status():
            for line in self.process.stderr:
                if m := re.fullmatch(rb'capture-pid=(\d+)\s*',line):
                    self.capture_pid = int(m[1])
                if b'listening on lo,' in line:
                    self.ready.set()
                if m := re.search(rb'(\d+) packets? dropped by kernel',line):
                    self.drops=int(m[1])
        self.threads=[threading.Thread(target=f,daemon=True) for f in (consume,status)]
        for t in self.threads: t.start()
        if not self.ready.wait(6):
            self.__exit__(None,None,None)
            raise RuntimeError('No capture on the private peer loopback port')
        return self

    def __exit__(self, *_):
        if self.process.poll() is None:
            # Signal tcpdump itself after its -Z privilege drop, so the final
            # libpcap drop count is emitted even when sudo has a monitor parent.
            if self.capture_pid and self.ready.is_set():
                try: os.kill(self.capture_pid, signal.SIGINT)
                except ProcessLookupError: pass
            else:
                self.process.terminate()
        self.process.wait(timeout=8)
        for t in self.threads: t.join(2)
        Path(self.output).write_text(json.dumps({'clock':'Linux host monotonic milliseconds','kernel_drops':self.drops,
            'flows':self.flows},separators=(',',':'))+'\n')
