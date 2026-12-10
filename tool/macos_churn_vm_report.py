"""Darwin region accounting from a single fixture process. Values in bytes."""
from collections import Counter

GROUP = ('tag', 'external', 'share', 'writable', 'executable')
MEASURES = ('regions', 'virtual_bytes', 'resident', 'dirty', 'reusable', 'swapped', 'cow_private')
TASK = ('phys_footprint', 'resident_size', 'internal', 'external', 'reusable', 'compressed',
        'device', 'purgeable_volatile_pmap', 'ledger_purgeable_nonvolatile',
        'ledger_tag_network_nonvolatile', 'ledger_tag_network_nonvolatile_compressed')
TAGS = {0:'untagged', 1:'MALLOC', 2:'MALLOC_SMALL', 3:'MALLOC_LARGE', 4:'MALLOC_HUGE',
        6:'REALLOC', 7:'MALLOC_TINY', 8:'MALLOC_LARGE_REUSABLE', 9:'MALLOC_LARGE_REUSED',
        11:'MALLOC_NANO', 12:'MALLOC_MEDIUM', 13:'MALLOC_PROB_GUARD', 20:'MACH_MSG',
        21:'IOKIT', 22:'VM_RECLAIM', 30:'STACK', 31:'GUARD', 32:'SHARED_PMAP', 33:'DYLIB',
        34:'OBJC_DISPATCHERS', 35:'UNSHARED_PMAP', 41:'FOUNDATION', 60:'DYLD', 61:'DYLD_MALLOC',
        73:'OS_ALLOC_ONCE', 74:'LIBDISPATCH', 82:'SWIFT_RUNTIME', 83:'SWIFT_METADATA',
        87:'SKYWALK', 89:'LIBNETWORK'}
SHARE = {1:'copy-on-write', 2:'private', 3:'empty', 4:'shared', 5:'true shared',
         6:'private aliased', 7:'shared aliased', 8:'large page'}


def region_delta(before, after):
    """Report mapping changes separately from the independently sampled task ledger."""
    tables = [{tuple(g[k] for k in GROUP): g for g in row['groups']} for row in (before,after)]
    changes = []
    for key in sorted(tables[0].keys() | tables[1].keys()):
        a, b = [t.get(key, {}) for t in tables]
        delta = {m:b.get(m, 0) - a.get(m, 0) for m in MEASURES}
        if any(delta.values()):
            changes.append({**dict(zip(GROUP,key)), 'tag_name':TAGS.get(key[0], f'tag {key[0]}'),
                            'share_name':SHARE.get(key[2], f'mode {key[2]}'), **delta})
    changes.sort(key=lambda g:max(abs(g[m]) for m in ('dirty','resident','reusable','swapped')), reverse=True)
    return {'task':{m:after['task'][m]-before['task'][m] for m in TASK}, 'groups':changes}


def vm_accounting(measured, idle, measured_pid, idle_pid):
    expected = [('baseline_start',0),('before_burst',1),('drain_60',1),('drain_60',2),
                ('drain_60',3),('after_gc_5s',3),('after_return_pages_5s',3)]
    controls = [('baseline_start',0),('idle_before_gc',0),('idle_control_after_gc',0)]
    for rows, stages, pid in ((measured,expected,measured_pid),(idle,controls,idle_pid)):
        if [(r['stage'],r['round']) for r in rows] != stages or any(r['pid']!=pid for r in rows):
            raise ValueError('Missing same-process VM snapshot or incorrect sequence')
        for r in rows:
            groups = r.get('groups',[])
            if (r['page_size'] not in (4096,16384) or not r['capture_ns'] or r['task']['phys_footprint']<=0
                    or any(r['task'].get(k) is None for k in TASK)
                    or sum(g['regions'] for g in groups)!=r['leaf_count'] or r['leaf_count']<=0
                    or any(v!=1 for v in Counter(tuple(g[k] for k in GROUP) for g in groups).values())
                    or any(g[k]<0 for g in groups for k in MEASURES)):
                raise ValueError('Invalid VM ledger or incomplete/duplicate leaf groups')
    if measured_pid==idle_pid:
        raise ValueError('VM control must be a distinct fresh process')
    phases = {'cold_to_natural_end': (measured[1],measured[4]), 'first_to_third_cooldown':(measured[2],measured[4]),
              'gc_effect':(measured[4],measured[5]), 'scavenge_effect':(measured[5],measured[6]),
              'cold_to_after_return_pages':(measured[1],measured[6]),
              'idle_initial_to_profiled_baseline':(idle[0],idle[1]), 'idle_gc_effect':(idle[1],idle[2])}
    return {'snapshot_count':len(measured),'idle_snapshot_count':len(idle),
            'max_capture_ms':max(r['capture_ns'] for r in [*measured,*idle])/1e6,
            'phases':{name:region_delta(a,b) for name,(a,b) in phases.items()}}
