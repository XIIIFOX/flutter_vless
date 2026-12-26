#!/usr/bin/env python3
"""Verify that the default Example actually resolved every plugin from this checkout."""
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import url2pathname


def verify(repo):
    config = repo / 'example/.dart_tool/package_config.json'
    packages = json.loads(config.read_text(encoding='utf-8'))['packages']
    targets = {'flutter_vless': repo}
    for platform in ('android', 'macos', 'windows', 'platform_interface'):
        name = 'flutter_vless_' + platform
        targets[name] = repo / 'packages' / name
    for name, target in targets.items():
        entry, = (p for p in packages if p['name'] == name)
        uri = urlsplit(urljoin(config.as_uri(), entry['rootUri']))
        if (uri.scheme != 'file' or uri.netloc not in ('', 'localhost')
                or Path(url2pathname(uri.path)).resolve() != target.resolve()):
            raise SystemExit(f'{name} resolved outside its checkout path: {entry["rootUri"]}')
    print('Example resolved the root plugin and all four federated packages from this checkout.')


if __name__ == '__main__':
    verify(Path(__file__).resolve().parents[1])
