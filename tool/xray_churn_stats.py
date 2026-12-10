"""Read the serving Xray runtime's Go counters over its owned loopback StatsService."""
import json
import subprocess


def go_stats(core, api_port):
    raw = subprocess.check_output([str(core),"api","statssys",f"-server=127.0.0.1:{api_port}","-timeout=2"],
                                  timeout=5,text=True)
    stats = {k.lower():int(v) for k,v in json.loads(raw).items()}
    assert stats.get("alloc",0)>0 and stats.get("sys",0)>=stats["alloc"], "Invalid Go StatsService sample"
    # Protobuf JSON may omit zero-valued counters.
    return {k:stats.get(k,0) for k in ("alloc","totalalloc","sys","numgc","pausetotalns","liveobjects","numgoroutine")}
