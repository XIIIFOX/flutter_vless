#!/usr/bin/env python3
"""Export an iPhone UDP hour from a local receipt and two Instruments tables.

The inputs can contain sensitive data. Publish only the validated output.
The output contains no paths, process IDs, absolute timestamps or network names.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import runpy
import subprocess
import tempfile
import xml.etree.ElementTree as ET

check = runpy.run_path(str(Path(__file__).with_name('check-hour.py')))
require = check['require']
seconds = check['SECONDS']
fields = (
    'udpFlows planned sent received payloadSize verifiedBytes seconds mbps rate rateOK '
    'burst maxGapMs maxSenderLagMs maxSendGapMs setupRTTMs setupTotalMs socketReceiveBytes '
    'lost reordered badPackets duplicates unsent wrongClient missingRanges exact restored disconnected'
).split()
events = ['context-switch', 'interrupt-wakeups', 'sys-calls-unix', 'faults', 'vm-page-ins']
memory = ['memory-physical-footprint', 'memory-resident-size', 'memory-compressed', 'thread-count']
time_fields = ['time', 'cpu-total-user', 'cpu-total-system']


def table(path):
    tree = ET.parse(path)
    names = [e.findtext('mnemonic') for e in tree.iter('col')]
    require(len(names) == len(set(names)) and all(names), 'Expected one Instruments table')
    objects = {e.get('id'): e for e in tree.iter() if e.get('id')}
    for row in tree.iter('row'):
        require(len(names) == len(row), 'Incomplete Instruments row')
        yield {name: objects[e.get('ref')] if e.get('ref') else e for name, e in zip(names, row)}


def thermal(path):
    result = []
    for row in table(path):
        state = row['thermal-state'].text
        require(state in ('Nominal', 'Fair', 'Serious', 'Critical', 'Unknown'), 'Invalid thermal state')
        start, end = int(row['start'].text), int(row['end'].text)
        require(0 <= start < end, 'Invalid thermal timestamps')
        result.append(dict(state=state, start_ns=start, end_ns=end))
    require(result, 'Missing thermal samples')
    return result


def counters(path, output):
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(['end_s', 'width_ns', 'user_ns', 'system_ns', 'cpu_percent',
                     'sysmon_percent', 'footprint_bytes', 'rss_bytes', 'compressed_bytes',
                     'threads'] + [name.replace('-', '_') for name in events])
    pid = previous = None
    stopped = False
    for row in table(path):
        current = int(row['pid'].text)
        require(row['process'].get('fmt', '').startswith('XrayTunnel (') and
                (pid is None or pid == current), 'Expected one XrayTunnel process')
        pid = current
        if row['recently-died'].text == '1':
            stopped = True
            continue
        require(not stopped, 'Process restarted')
        values = [int(row[k].text) for k in time_fields + events]
        if previous is not None:
            width, user, system, *extra = [b - a for a, b in zip(previous, values)]
            require(width > 0, 'Nonpositive interval length')
            percent = float(row['cpu-percent'].text)
            require(math.isfinite(percent), 'Invalid Instruments CPU')
            writer.writerow([round(values[0] / 1e9, 6), width, user, system,
                             round((user + system) * 100 / width, 5), round(percent, 5),
                             *[int(row[k].text) for k in memory], *extra])
        previous = values


def bins(path, counts, total):
    require(len(counts) >= seconds * 10 and all(type(n) is int and n >= 0 for n in counts)
            and sum(counts) == total, 'Incomplete packet series')
    with path.open('w', newline='') as output:
        writer = csv.writer(output, lineterminator='\n')
        writer.writerow(['second'] + [f'packets_{i * 100}ms' for i in range(10)])
        for i in range(seconds):
            writer.writerow([i] + counts[10*i:10*i+10])
    return sum(counts[10*seconds:])


def summary(data):
    expected = dict(phase='loopback-udp', stage='complete', loopbackTransport='ws-tls-udp',
                    udpStep='verified', sendErrno=0, receiveErrno=0)
    require(all(data.get(k) == v for k, v in expected.items()), 'Unexpected run or socket error')
    require(all(type(data[k]) in (bool, float, int) for k in fields), 'Non-numeric receipt value')
    require(data['udpFlows'] == len(data['perFlow']) == 1, 'Expected one UDP flow')
    flow = data['perFlow'][0]
    require(flow['index'] == 0 and all(flow[key] == data[key] for key in
            ('sent', 'received', 'verifiedBytes', 'badPackets', 'duplicates', 'lost',
             'unsent', 'wrongClient', 'reordered')), 'Inconsistent flow receipt')
    result = {k: data[k] for k in fields}
    result.update(loopbackTransport=expected['loopbackTransport'], udpStep=expected['udpStep'])
    return result


def export(source, process_xml, thermal_xml, digest, destination):
    # Validate the complete recording before making any files public.
    # Failed CPU targets must still produce a replayable measurement.
    require(not destination.exists(), 'Choose a new output directory')
    data = json.loads(source.read_text())
    record = summary(data)
    record['extension_sha256'] = digest
    record['thermal'] = thermal(thermal_xml)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        work = Path(tmp)
        record['drainPackets'] = bins(work / 'delivery.csv', data['receivedBy100ms'], data['received'])
        record['sentAfterHour'] = bins(work / 'offered.csv', data['sentBy100ms'], data['sent'])
        (work / 'receipt.json').write_text(json.dumps(record, sort_keys=True, indent=2, allow_nan=False) + '\n')
        with (work / 'intervals.csv').open('w', newline='') as out:
            counters(process_xml, out)
        check['delivery'](work)
        check['intervals'](work)
        destination.mkdir()
        for path in work.iterdir():
            path.rename(destination / path.name)


def verified_extension(ordinary, driver):
    require(not ordinary.samefile(driver), 'Provide both app bundles')
    paths = [app / 'PlugIns' / 'XrayTunnel.appex' for app in (ordinary, driver)]
    for app in (ordinary, driver):
        subprocess.run(['codesign', '--verify', '--deep', '--strict', app], check=True)
    subprocess.run(['diff', '-qr', *paths], check=True)
    return hashlib.sha256((paths[0] / 'XrayTunnel').read_bytes()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('ordinary', 'driver', 'receipt', 'process_xml', 'thermal_xml', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    export(args.receipt, args.process_xml, args.thermal_xml,
           verified_extension(args.ordinary, args.driver), args.output)
