"""Generate only a disposable probe in the Intel replay job."""
from pathlib import Path
import sys

from adapter_cpu import instrument_adapter
from instrument import pace, replace


def prepare(source):
    wait = '''let wait = scheduledAt - ProcessInfo.processInfo.systemUptime
                if wait > 0 { Thread.sleep(forTimeInterval: wait) }'''
    swift = replace(source, wait, wait + '''
                let payloadStartedAt = ProcessInfo.processInfo.systemUptime''')
    swift = replace(pace(swift), 'let scheduledAt = started + Double(index) / Double(chunksPerSecond)',
                    'let scheduledAt = started + replayDeadline(index, total: chunks)')
    schedule = Path(__file__).with_suffix('.swift').read_text()
    swift = replace(swift, 'private struct OriginDeadlines {', schedule + '\nprivate struct OriginDeadlines {')
    return instrument_adapter(swift)


if __name__ == '__main__':
    source = Path(sys.argv[1])
    source.write_text(prepare(source.read_text()))
