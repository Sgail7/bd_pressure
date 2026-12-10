#!/usr/bin/env python3
"""Prepare pre-patched files for offline installation from a local release."""
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import json
from pathlib import Path

from install import digest, source_payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new or empty staging directory')
    args = parser.parse_args()
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        parser.error(f'payload staging directory is not empty: {root}')
    index = {}
    for name, (data, original) in sorted(source_payload(web=True, include_kapat_web=True).items()):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        index[name] = dict(sha256=digest(data), original_sha256=original)
    (root / 'printer-payload.json').write_text(json.dumps(index, indent=2) + '\n')


if __name__ == '__main__':
    main()
