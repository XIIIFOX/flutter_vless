#!/usr/bin/env python3
"""Qualify production GeoDAT and XDRIVE ownership independently of the DNS experiment."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import test_core31_followups as focused


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-runtime', required=True, action='store_true')
    parser.add_argument('--go', default='go')
    args = parser.parse_args(argv)
    if not focused.runtime_authorized():
        parser.error('Runtime execution requires CI=true; Darwin also requires GITHUB_ACTIONS=true')
    evidence = focused.ROOT / 'build/managed_service_runtime'
    if evidence.exists() or evidence.is_symlink():
        parser.error('Managed runtime evidence already exists, use a fresh checkout')
    evidence.mkdir(parents=True, mode=0o700)
    runner = focused.common
    runner.EVIDENCE = evidence
    environment = focused.child_environment(os.environ)
    results = []
    report = {'core_pin': focused.PIN, 'results': results, 'success': False,
              'scope': 'ordinary managed services', 'published_runtime_bytes': False}
    try:
        script = Path(__file__).resolve()
        report['runner_sha256'] = focused.digest(script)
        report['root_source_sha256'] = focused.source_snapshot()
        source, cache, before = focused.pinned_source(args.go, evidence, environment, results, report)
        applier = focused.load_module(focused.ROUTING / 'apply.py', 'managed_service_applier')
        # Build GeoDAT with the same managed-service patches as the published
        # Core. The shared harness prepares an independent XDRIVE copy and
        # exercises both restored-original and cancellation-negative controls.
        core = evidence / 'GeoData'
        applier.copy_and_apply_lifetimes(source, core, go=args.go, caches=[cache], routing=False)
        report['geodata_source_sha256'] = focused.tree_snapshot(core)
        binary = evidence / ('geodata.test.exe' if os.name == 'nt' else 'geodata.test')
        runner.checked('geodata-compile', [args.go, 'test', '-c', '-o', str(binary), './app/geodata'],
                       cwd=core, environment=environment, seconds=300, results=results)
        runner.run_managed_service_runtime(source, core, args.go, environment, results, report)
        if focused.source_snapshot() != report['root_source_sha256'] or focused.digest(script) != report['runner_sha256']:
            raise ValueError('Managed service inputs changed during verification')
        focused.verify_tree(core, report['geodata_source_sha256'])
        focused.verify_tree(source, before)
        report.update(success=True, root_inputs_unchanged=True, module_cache_source_unchanged=True,
                      geodata_source_unchanged=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report.update(error_type=type(error).__name__, error=str(error))
        print(f'Managed service runtime failed: {error}', file=sys.stderr)
    finally:
        (evidence / 'result.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
