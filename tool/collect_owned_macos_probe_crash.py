#!/usr/bin/env python3
"""Extract limited frames only from a hosted probe's PID-, pathname- and Mach-O UUID-matched .ips report."""
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import time

LIMIT=8*1024*1024
NONE={'matched':False}
SYSTEM=re.compile(r'(lib(?:system|swift|objc|dispatch|dyld|c\+\+)[\w.+-]*\.dylib|dyld|CoreFoundation|Foundation|Security|Network)')


def extract(path,binary,pid,started,uuid):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
        info=os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>LIMIT or info.st_mtime<started: return None
        raw=f.read(LIMIT+1)
    if len(raw)>LIMIT: return None
    text=raw.decode().strip()
    header,pos=json.JSONDecoder().raw_decode(text)
    body=json.loads(text[pos:]) if text[pos:].strip() else header
    if body.get('pid')!=pid or body.get('procPath')!=str(binary) or body.get('procName')!=binary.name: return None
    images=body.get('usedImages',[])
    if not any(i.get('uuid','').lower()==uuid and i.get('path')==str(binary) for i in images): return None
    threads=body.get('threads',[])
    ix=body.get('faultingThread')
    if type(ix)!=int or not 0<=ix<len(threads):
        ix=next((i for i,t in enumerate(threads) if t.get('triggered') is True),None)
    result={'matched':True,'uuid':uuid,'frames':[]}
    exc=body.get('exception',{})
    if exc.get('signal') in ('SIGSEGV','SIGABRT','SIGBUS','SIGILL','SIGTRAP','SIGFPE'):
        result['signal']=exc['signal']
    if exc.get('type') in ('EXC_BAD_ACCESS','EXC_CRASH','EXC_RESOURCE','EXC_BAD_INSTRUCTION','EXC_BREAKPOINT'):
        result['exception']=exc['type']
    for frame in (threads[ix].get('frames',[])[:20] if ix is not None else []):
        image_id,offset=frame.get('imageIndex'),frame.get('imageOffset')
        if type(image_id)!=int or not 0<=image_id<len(images) or type(offset)!=int or not 0<=offset<2**40: continue
        image=images[image_id]
        own=image.get('path')==str(binary) and image.get('uuid','').lower()==uuid
        name=image.get('name','')
        entry={'image':'probe' if own else name if SYSTEM.fullmatch(name) else 'other','image_offset':offset}
        sym=frame.get('symbol','')
        if own and not sym and type(image.get('base'))==int:
            base=image['base']
            try: sym=subprocess.check_output(['xcrun','atos','-o',str(binary),'-l',hex(base),hex(base+offset)],
                text=True,stderr=subprocess.DEVNULL,timeout=2).split(' (in ',1)[0].strip()
            except (OSError,subprocess.SubprocessError): sym=''
        if entry['image']!='other' and re.fullmatch(r'[\w.$<>~* +()-]{1,240}',sym) and not sym.startswith('0x'):
            entry['symbol']=sym
        result['frames'].append(entry)
    return result


def collect(binary,pid,started):
    text=subprocess.check_output(['xcrun','dwarfdump','--uuid',str(binary)],text=True,timeout=5)
    uuids=re.findall(r'^UUID: ([0-9A-Fa-f-]{36}) ',text,re.M)
    if len(uuids)!=1: return NONE
    dirs=[Path('/Library/Logs/DiagnosticReports'),Path('/var/root/Library/Logs/DiagnosticReports')]
    if runner:=os.environ.get('SUDO_USER'):
        dirs.append(Path(pwd.getpwnam(runner).pw_dir)/'Library/Logs/DiagnosticReports')
    for _ in range(12):
        for directory in dirs:
            try: paths=sorted(directory.glob(binary.name+'*.ips'),key=lambda p:p.stat().st_mtime,reverse=True)[:12]
            except OSError: continue
            for path in paths:
                try: result=extract(path,binary,pid,started,uuids[0].lower())
                except (OSError,ValueError,TypeError,AttributeError,RecursionError): continue
                if result: return result
        time.sleep(1)
    return NONE


if __name__=='__main__':
    result=NONE
    try:
        binary=Path(sys.argv[1]).resolve(strict=True)
        if binary.name=='probe' and binary.parent.name in ('tcp','tcp-nodelay','tcp-joined') and binary.parent.parent.name=='default-runtime':
            result=collect(binary,int(sys.argv[2]),float(sys.argv[3]))
    except (OSError,ValueError,KeyError,subprocess.SubprocessError): pass
    print(json.dumps(result))
