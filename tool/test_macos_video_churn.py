import copy
import json
from pathlib import Path
import unittest

from summarize_macos_video_churn import (FIELDS, COUNTERS, GO_CLASSES, GO_FIELDS, WAVES,
    FIELD_FOOTPRINT_GROWTH_BYTES, STATIC_PROFILES, verify_traffic, verify_samples,
    verify_natural_coverage, verify_profiles, verify_thresholds, memory_interpretation)


def resources():
    rows=[]
    for t in range(-1,3661):
        active=int(0<=t<3600)
        made=int(t>=0)
        for start in WAVES:
            made+=min(200,max(0,t-start)*10)
            active+=3 if start<t<start+20 else 0
        row=dict.fromkeys((*FIELDS,*COUNTERS),0)
        row.update(phase='video',seq=t+1,pid=314,video_elapsed_s=t,
                   rss_bytes=1000000,footprint_bytes=500000,go={k:10 for k in GO_FIELDS},
                   go_classes={k:0 for k in GO_CLASSES},process_cpu_s=(t+1)/100,
                   bridge_up_packets=t+1,bridge_down_packets=t+1,hev_created=made,
                   hev_destroyed=made-active,hev_live=active,hev_peak=4,hev_ring_bytes=65536*active,
                   hev_ring_peak_bytes=65536*4)
        rows.append(row)
    return rows


def traffic():
    file=Path(__file__).parent/'fixtures'/'macos_video_field_profile.json'
    profile=json.loads(file.read_text())
    windows=[]
    for i,(up,down,gap) in enumerate(profile['windows']):
        windows.append(dict(seq=i,unobserved_ms=gap,expected_up=up,expected_down=down,verified_up=up,verified_down=down,
                            last_up_s=(i+1)*5 if up else None,last_down_s=(i+1)*5 if down else None))
    v=dict(connections=1,origin_verified_eof=True,client_verified_eof=True,
           windows=windows, max_send_lateness_s=.2, outer_tcp=dict(syn=1,syn_ack=1,with_fin=1,
           reset_before_fin=0,syn_ack_to_first_fin_s=3600))
    rounds=[]
    for idx,t in enumerate(WAVES,1):
        rounds.append(dict(round=idx,start_s=t,actual_start_s=t+.05,connections=200,origin_verified=200,client_verified_eof=200,
                           duration_s=20,offered_connections_per_s=10,hold_s=.32,upload_bytes=1024000,
                           download_bytes=1638400,launch_span_s=19.9,max_schedule_error_s=.01,
                           median_connection_lifetime_s=.35,outer_tcp=dict(syn=200,syn_ack=200,with_fin=200,
                           reset_before_fin=0,median_syn_ack_to_first_fin_s=.34),
                           application_median_s=dict(first_byte=.32,last_byte=.33,eof=.35)))
    for i,name in enumerate(('upload','download')):
        v[name+'_sha256']=v['origin_'+name+'_sha256']='a'*64
        v[name+'_bytes']=sum(w[i] for w in profile['windows'])
    return profile,dict(source_csv_sha256=profile['source_csv_sha256'],duration_s=3600,bin_s=5,origin_accepted=601,outer_capture_kernel_drops=0,video=v,rounds=rounds)


class VideoTests(unittest.TestCase):
    def test_field_shape_and_end_to_end_evidence(self):
        profile,r=traffic()
        verify_traffic(r,profile)
        tests=[
            lambda z:z.update(duration_s=3599),
            lambda z:z['video']['windows'].pop(700),
            lambda z:z['video']['windows'][500].update(expected_down=1,verified_down=1),
            lambda z:z['video']['windows'][650].update(last_down_s=100),
            lambda z:z['video'].update(origin_upload_sha256='b'*64),
            lambda z:z['video']['outer_tcp'].update(syn_ack_to_first_fin_s=3300),
            lambda z:z['rounds'][1]['outer_tcp'].update(with_fin=199),
            lambda z:z['rounds'][2].update(actual_start_s=3350),
            lambda z:z.update(outer_capture_kernel_drops=1),
        ]
        for change in tests:
            value=copy.deepcopy(r)
            change(value)
            with self.assertRaises(ValueError):
                verify_traffic(value,profile)

    def test_memory_ranges_and_natural_vs_intervention(self):
        rows=resources(); limit=FIELD_FOOTPRINT_GROWTH_BYTES
        for r in rows:
            if r['video_elapsed_s']>0:
                r['footprint_bytes']+=limit*2
        profiles={'natural_end':{'video_elapsed_s':3660}}
        rows.append(dict(rows[-1],video_elapsed_s=3666,phase='after_gc',footprint_bytes=limit*10))
        measured=verify_natural_coverage(rows,profiles)
        m=memory_interpretation(measured)
        self.assertTrue(m['cold_to_natural_peak']['reached_field_delta'])
        self.assertFalse(m['largest_50s_after_20min_including_final_drain']['reached_field_delta'])
        self.assertFalse(m['pre1_to_natural_peak']['reached_field_delta'])
        # A late transient that has fully recovered at the final snapshot is still discoverable.
        for r in measured:
            if 3559<=r['video_elapsed_s']<=3565: r['footprint_bytes']+=limit
        m=memory_interpretation(measured)
        self.assertEqual(m['largest_50s_during_video_after_20min']['delta_footprint_bytes'],limit)
        self.assertTrue(m['waves'][2]['pre_to_peak_through_50s']['reached_field_delta'])
        self.assertFalse(m['pre1_to_natural_end']['reached_field_delta'])

    def test_threshold_collapse_and_absence_of_snapshot(self):
        # Four instantaneous crossings coincide with the fixed mid1 profile.
        # All are tracked against both 50s and pre1 baselines, one file pair.
        times=[3260,3299,3310]
        rows=[dict(seq=i,video_elapsed_s=t,phase='video',scheduled_tick_s=t,footprint_bytes=0)
              for i,t in enumerate(times)]
        rows[-1]['footprint_bytes']=FIELD_FOOTPRINT_GROWTH_BYTES
        p=dict(label='mid1',seq=2,footprint_bytes=rows[-1]['footprint_bytes'],video_elapsed_s=3310,after_intervention=False,
               profile_start_video_s=3310,profile_end_video_s=3310.01,heap_write_s=.006,vm_read_s=.004,
               post_profile_footprint_bytes=rows[-1]['footprint_bytes'],threshold_events=[])
        for scope,prefix,src in (('late_rolling50','rise',3260),('from_pre1','pre_rise',3299)):
            for level,n in [('4',4*1024**2),('8',8*1024**2),('13',13*1024**2),('17',FIELD_FOOTPRINT_GROWTH_BYTES)]:
                p['threshold_events'].append(dict(label=prefix+level,scope=scope,source_elapsed_s=src,source_bytes=0,
                                                  delta_bytes=FIELD_FOOTPRINT_GROWTH_BYTES,threshold_bytes=n))
        p['crossed_labels']=[e['label'] for e in p['threshold_events']]
        self.assertEqual(len(verify_thresholds({'mid1':p},rows)),8)
        with self.assertRaises(ValueError):
            verify_thresholds({},rows)
        p['threshold_events'][0]['delta_bytes']-=1
        with self.assertRaises(ValueError):
            verify_thresholds({'mid1':p},rows)

    def test_slow_growth_is_not_a_50_second_event(self):
        rows=resources()
        for r in rows:
            t=max(0,r['video_elapsed_s']-1200)
            r['footprint_bytes']+=t*10000
        m=memory_interpretation(rows)
        self.assertTrue(m['largest_drawup_after_20min']['reached_field_delta'])
        self.assertLess(m['largest_50s_after_20min_including_final_drain']['delta_footprint_bytes'],1000000)

    def test_invalid_or_incomplete_resources(self):
        rows=resources()
        verify_samples(rows)
        for change in (lambda r:r.pop(1750), lambda r:r[-1].update(pid=316),
                       lambda r:r[1200]['go_classes'].clear(),lambda r:r[500].update(hev_destroyed=77)):
            changed=copy.deepcopy(rows)
            change(changed)
            with self.assertRaises((ValueError, KeyError)):
                verify_samples(changed)
        with self.assertRaises(ValueError):
            verify_natural_coverage(rows[:-11],{'natural_end':{'video_elapsed_s':3660}})

    def test_profile_before_and_during_each_burst(self):
        data=[dict(label=k,video_elapsed_s=t,pid=314) for k,t in {'cold':-1,**STATIC_PROFILES,
              'after_gc':3665,'after_return_pages':3670}.items()]
        rows=resources()+[dict(video_elapsed_s=3665),dict(video_elapsed_s=3670)]
        verify_profiles(data,rows)
        for changed in ([p for p in data if p['label']!='mid3'],[dict(p,video_elapsed_s=3600) if p['label']=='pre3' else p for p in data],
                        [*data[:-2],data[-1],data[-2]]):
            with self.assertRaises(ValueError):
                verify_profiles(changed,rows)


if __name__=='__main__':
    unittest.main()
