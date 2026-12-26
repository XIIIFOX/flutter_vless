#!/usr/bin/env python3
"""Summarize an isolated 1 ms Time Profiler pilot of the signed VPN extension.

The link map is specific to the candidate builds. Recheck the symbol order
before applying these ranges to a different producer or linker.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import runpy
import subprocess
import xml.etree.ElementTree as ET

export = runpy.run_path(str(Path(__file__).parent.parent / 'export-hour.py'))
require = export['require']
groups = ['go', 'hev', 'channel', 'other']
markers = ['fv_tx_group', 'flv_udp_v1_rx_pop', 'fv_ios_offer', 'fv_transfer', 'fv_remove']
seconds = range(4, 42)


def image_layout(binary):
    def run(*cmd):
        return subprocess.check_output(['xcrun', *cmd, binary], text=True)

    image, = re.findall(r'UUID: ([0-9A-Fa-f-]+) \(arm64\)', run('dwarfdump', '--uuid'))
    segment, = re.findall(r'segname __TEXT\s+vmaddr (0x[0-9A-Fa-f]+)', run('otool', '-l'))
    base = int(segment, 16)
    text = sorted((int(row.split()[0], 16) - base, row.split()[-1])
                  for row in run('nm', '-m').splitlines() if '(__TEXT,__text)' in row)
    symbols = {name: address for address, name in text}
    go = symbols['_runtime.text']
    channel = symbols['_fv_tx_register']
    hev = symbols['_hev_rbtree_node_next']
    end = next(addr for addr, _ in text if addr > symbols['_hev_task_execute'])
    require(0 < go < symbols['_runtime.etext'] < channel < symbols['_fv_tx_group']
            < symbols['_flv_udp_receiver_v1'] < hev < end, 'Unexpected symbol order')
    return image.lower(), (go, channel, hev, end)


def measure(xml, image, layout):
    go, channel, hev, end = layout
    tree = ET.parse(xml)
    objects = {e.get('id'): e for e in tree.iter() if e.get('id')}
    columns = [e.findtext('mnemonic') for e in tree.iter('col')]
    require(len(columns) == len(set(columns)), 'Expected one time-profile table')

    def resolve(e):
        return objects[e.get('ref')] if e.get('ref') else e

    def classify(stack):
        # Walk from the leaf. An OS call is charged to its nearest
        # recognized caller in the provider image.
        for entry in stack:
            if entry.tag != 'frame':
                continue
            frame = resolve(entry)
            if not len(frame):
                continue
            obj = resolve(frame[0])
            if obj.get('name') != 'XrayTunnel':
                continue
            require(obj.get('UUID', '').lower() == image, 'Different extension image')
            pc = int(frame.get('addr'), 16) - int(obj.get('load-addr'), 16)
            if go <= pc < channel:
                return 'go', None
            if channel <= pc < hev:
                return 'channel', frame.get('name')
            if hev <= pc < end:
                return 'hev', None
        return 'other', None

    result = {s: Counter() for s in seconds}
    total = Counter()
    processes = set()
    for row in tree.iter('row'):
        require(len(columns) == len(row), 'Incomplete time-profile row')
        data = {k: resolve(e) for k, e in zip(columns, row)}
        t = int(data['time'].text) // 1_000_000_000
        if t not in result:
            continue
        process = data['process'].get('fmt', '')
        processes.add(process)
        require(process.startswith('XrayTunnel (') and len(processes) == 1, 'Expected one provider')
        require(int(data['weight'].text) == 1_000_000, 'Expected 1 ms samples')
        core = re.fullmatch(r'CPU \d+ \(([ES]) Core\)', data['core'].get('fmt', ''))
        require(core, 'Unknown processor label')
        group, marker = classify(data['stack'])
        result[t][group] += 1
        result[t][core[1].lower() + '_core'] += 1
        total[group] += 1
        if marker in markers:
            total[marker] += 1
    require(all(result.values()), 'Missing pilot interval')
    return result, total


def main(args):
    digest = export['verified_extension'](args.ordinary, args.driver)
    image, layout = image_layout(args.ordinary / 'PlugIns/XrayTunnel.appex/XrayTunnel')
    data, counts = measure(args.xml, image, layout)
    summary = dict(time_start_s=seconds.start, time_end_s=seconds.stop, sample_weight_ns=1_000_000,
                   extension_sha256=digest, boundaries=list(map(hex, layout)),
                   counts={g: counts[g] for g in groups}, markers={m: counts[m] for m in markers})
    args.output.mkdir()
    for name, keys in [('stacks', groups), ('cores', ['e_core', 's_core'])]:
        with (args.output / f'pilot-{name}.csv').open('w', newline='') as file:
            writer = csv.writer(file, lineterminator='\n')
            writer.writerow(['trace_second', *(key + '_samples' for key in keys)])
            for t, row in data.items():
                writer.writerow([t, *(row[key] for key in keys)])
    (args.output / 'pilot.json').write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('ordinary', 'driver', 'xml', 'output'):
        parser.add_argument(name, type=Path)
    main(parser.parse_args())
