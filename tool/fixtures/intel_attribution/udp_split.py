"""Extend the generated macOS UDP fixture with an optional separate Xray owner."""
from pathlib import Path
import sys

from instrument import replace


def generate(text):
    helper = Path(__file__).with_suffix('.swift').read_text()
    anchor = '@main\nprivate struct EmbeddedUDPProbe'
    text = replace(text, anchor, helper + '\n' + anchor)
    args = '        let args = Array(CommandLine.arguments.dropFirst())'
    text = replace(text, args, args + '''
        if args.first == UDPXrayOwner.childArgument { return try UDPXrayOwner.serve(args) }''')
    start = text.index('        var nativeError: NSError?')
    end = text.index('        let flow = ProbeFlow()', start)
    text = replace(text, text[start:end], '''        let xray = UDPXrayOwner()
        try xray.start(JSONSerialization.data(withJSONObject: document))
        defer { try? xray.stop() }
''')
    text = replace(text, 'mode, shutdownWorker)', 'mode, xray, shutdownWorker)\n        try xray.stop()')
    signature = 'mode: String, stop: () -> Void) throws {'
    if text.count(signature) != 2:
        raise ValueError('Expected generated fanout and pressure probes')
    text = text.replace(signature, 'mode: String, xray: UDPXrayOwner, stop: () -> Void) throws {')
    text = replace(text, 'typealias Sample = PacketBridgeProbe.ProcessSample',
                   'typealias Sample = UDPXrayOwner.Sample')
    text = text.replace('PacketBridgeProbe.ProcessSample(hev: worker)', 'xray.sample(hev: worker)')
    text = text.replace('Sample(hev: worker)', 'xray.sample(hev: worker)')
    for initial, interval, pad in [('begin', 'seconds', ' '*12), ('initial', 'elapsed', ' '*8)]:
        anchor = f'{pad}"cpu_pct": process * 100 / {interval},'
        extra = f'''{pad}"xray_split": xray.split, "xray_rss_bytes": end.xrayRSS,
{pad}"xray_peak_rss_bytes": end.xrayPeak,
{pad}"xray_cpu_pct": (end.xrayCPU - {initial}.xrayCPU) * 100 / {interval},
{pad}"local_cpu_pct": (end.local.cpuSeconds - {initial}.local.cpuSeconds) * 100 / {interval},
'''
        text = replace(text, anchor, extra + anchor)
    return text


if __name__ == '__main__':
    source, output = map(Path, sys.argv[1:3])
    if source.resolve() == output.resolve():
        raise ValueError('Use a disposable output file')
    output.write_text(generate(source.read_text()))
