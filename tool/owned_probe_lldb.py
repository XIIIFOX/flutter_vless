"""LLDB batch script for the controlled GitHub-hosted Intel fixture. No registers, memory or source paths."""
import json
import os
from pathlib import Path
import re
import resource
import signal

import lldb


def describe(process):
    states={lldb.eStopReasonSignal:'signal',lldb.eStopReasonException:'exception'}
    threads=[]
    for t in process:
        reason=t.GetStopReason()
        if reason not in states:
            continue
        frames=[]
        for i in range(min(32,t.GetNumFrames())):
            f=t.GetFrameAtIndex(i)
            mod=f.GetModule()
            name=mod.GetFileSpec().GetFilename() or ''
            if not re.fullmatch(r'[A-Za-z0-9._+-]{1,80}',name):
                name='other'
            addr=f.GetPCAddress().GetFileAddress()
            base=mod.GetObjectFileHeaderAddress().GetFileAddress()
            sym=f.GetFunctionName() or f.GetSymbol().GetName() or ''
            # Only include sanitized function names. Omit arguments, source files and inline local state.
            if '(' in sym: sym=sym.split('(',1)[0].strip()
            if not re.fullmatch(r'[\w.$:/<>~* +()-]{1,300}',sym) or any(x in sym for x in ('/Users/','/private/','://')):
                sym=None
            frame={'module':name,'symbol':sym}
            if base!=lldb.LLDB_INVALID_ADDRESS and 0<=addr-base<2**40:
                frame['image_offset']=addr-base
            frames.append(frame)
        event={'reason':states[reason],'frames':frames}
        description=t.GetStopDescription(512) or ''
        event['exception']=next((s for s in ('EXC_BAD_ACCESS','EXC_BAD_INSTRUCTION','EXC_BREAKPOINT','EXC_CRASH','SIGSEGV','SIGBUS','SIGABRT','SIGILL','SIGTRAP','SIGPIPE') if s in description),None)
        if reason==lldb.eStopReasonSignal and t.GetStopReasonDataCount():
            event['signal_number']=t.GetStopReasonDataAtIndex(0)
        threads.append(event)
    return threads


def main(debugger):
    # Keep launch entirely inside the dedicated hosted job and in a new private scratch directory.
    workspace=Path.cwd()
    paths=Path(os.environ['FV_PROBE_LLDB_FILES']).resolve()
    dest=paths/'lldb.json'
    receipt={'outcome':'not-launched','events':[],'target_status':125}
    def save():
        dest.write_text(json.dumps(receipt,indent=2)+'\n')
    save()
    target=debugger.GetSelectedTarget()
    binary=Path(str(target.GetExecutable())).resolve()
    allowed=workspace/'build/default-runtime'
    if not (os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ARCH')=='X64'
            and os.environ.get('GITHUB_REF')=='refs/heads/fr/macos-connected-progress-cpu'
            and binary.name=='probe' and binary.parent.parent==allowed
            and binary.parent.name in ('tcp','tcp-joined','tcp-legacy') and os.geteuid()==0):
        return
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    debugger.SetAsync(False)
    args=target.GetLaunchInfo()
    args.SetWorkingDirectory(str(workspace))
    args.SetLaunchFlags(args.GetLaunchFlags() & ~lldb.eLaunchFlagDisableASLR)
    args.SetEnvironmentEntries([k+'='+os.environ[k] for k in ('CI','GITHUB_ACTIONS','GITHUB_REF','GITHUB_EVENT_NAME','RUNNER_ENVIRONMENT','RUNNER_OS','RUNNER_ARCH','PATH')],True)
    args.AddOpenFileAction(1,str(paths/'out'),False,True)
    args.AddOpenFileAction(2,str(paths/'err'),False,True)
    error=lldb.SBError()
    process=target.Launch(args,error)
    if error.Fail() or not process.IsValid():
        receipt['outcome']='launch-error'
        save()
        return
    try:
        for _ in range(5):
            state=process.GetState()
            if state==lldb.eStateExited:
                code=process.GetExitStatus()
                # Darwin LLDB may return the terminating signal itself (e.g. 6 for SIGABRT).
                # Keep the debugger's exact code alongside the observed stop events.
                receipt.update(outcome='exited',debugger_exit_code=code,target_status=code if 0<=code<256 else 125)
                return
            if state not in (lldb.eStateStopped,lldb.eStateCrashed,lldb.eStateSuspended):
                receipt['outcome']='unexpected-state'
                return
            stopped=describe(process)
            if stopped:
                receipt['events'].append(stopped)
            receipt['outcome']='debugger-stop'
            save()
            if process.Continue().Fail():
                break
        receipt['outcome']='stopped-without-natural-exit'
    finally:
        save()
        if process.GetState()!=lldb.eStateExited:
            process.Kill()
