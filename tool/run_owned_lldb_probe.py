#!/usr/bin/env python3
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile


def main(output,argv):
    root=Path(__file__).resolve().parents[1]
    if not (os.environ.get('CI')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and os.environ.get('RUNNER_ARCH')=='X64' and os.geteuid()==0
            and len(argv)==7 and argv[1]=='--owned-vision' and argv[-2:]==['normal','--endpoint-default']):
        return 125
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    with tempfile.TemporaryDirectory(prefix='fv-lldb-') as scratch:
        files=Path(scratch)
        cmd=['xcrun','lldb','--no-lldbinit','--batch','-o','command script import '+str(root/'tool/owned_probe_lldb.py'),
             '-o','script owned_probe_lldb.main(lldb.debugger)','--',*argv]
        with subprocess.Popen(cmd,cwd=root,env={**os.environ,'FV_PROBE_LLDB_FILES':scratch},
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True) as p:
            try: p.wait(timeout=70)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGKILL)
                p.wait()
        try: d=json.loads((files/'lldb.json').read_text())
        except (ValueError,OSError): d={'outcome':'no-debugger-receipt','events':[],'target_status':125}
        output.write_text(json.dumps(d,indent=2)+'\n')
        # Forward the probe's public measurement lines only; never retain raw debugger output.
        for name in ('out','err'):
            if (files/name).is_file():
                with (files/name).open('rb') as f:
                    for line in f:
                        if line.startswith((b'MACOS_',b'PASS native ',b'FAIL native ',b'PROBE_')):
                            sys.stdout.buffer.write(line)
        print('PROBE_LLDB_OUTCOME='+d['outcome'],flush=True)
        return d['target_status']


if __name__=='__main__':
    sys.exit(main(Path(sys.argv[1]),sys.argv[2:]))
