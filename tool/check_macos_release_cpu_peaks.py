"""Check every sampled tunnel CPU window in a verified native macOS transfer."""
import argparse
import json
import math
from pathlib import Path


def check(report):
    if report.get('verified_continuity') is not True or report.get('exact_transfer_verified') is not True:
        raise ValueError('The transfer must pass the existing continuity and integrity checks')
    phases = report['expected_phase_seconds']
    if set(phases) != {'first_connection', 'reconnected'}:
        raise ValueError('Missing first connection or reconnect')
    peaks = {}
    breaches = []
    for phase, seconds in phases.items():
        samples = [row for row in report['windows'] if row['phase'] == phase]
        if seconds < 5 or len(samples) != seconds // 5:
            raise ValueError(f'{phase} has incomplete CPU coverage')
        peak = 0.0
        for sample in samples:
            cpu = sample.get('remaining_cpu_one_core_percent')
            if type(cpu) not in (int, float) or not math.isfinite(cpu) or cpu < 0:
                raise ValueError(f'{phase} has a missing or invalid tunnel CPU sample')
            if cpu >= 50:
                breaches.append(f'{phase} reached {cpu:.2f}% at {sample["elapsed_s"]:.2f} s')
            peak = max(peak, cpu)
        peaks[phase] = peak
    if breaches:
        raise ValueError(' | '.join(breaches))
    return peaks


def check_reports(paths):
    errors = []
    for path in paths:
        try:
            peaks = check(json.loads(path.read_text()))
            print(path, peaks)
        except (OSError, ValueError, TypeError, KeyError) as error:
            errors.append(f'{path}: {error}')
    if errors:
        raise ValueError('\n'.join(errors))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', nargs='+', type=Path)
    try:
        check_reports(parser.parse_args().reports)
    except ValueError as error:
        raise SystemExit(str(error))
