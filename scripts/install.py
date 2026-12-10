#!/usr/bin/env python3
"""Install or restore bdpressure extras; never edits printer.cfg or services."""
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def read_backup(path):
    if path.is_symlink():
        return {'kind': 'link', 'target': os.readlink(path)}
    if not path.exists():
        return {'kind': 'missing'}
    if not path.is_file():
        raise ValueError(f'Not a regular file: {path}')
    return dict(kind='file', data=base64.b64encode(path.read_bytes()).decode(),
                mode=stat.S_IMODE(path.stat().st_mode))


def verify_parent(root, path):
    # Reject symlinked directories below the explicit installation root.
    if not path.is_relative_to(root) or path == root:
        raise ValueError(f'Unexpected installation path: {path}')
    p = path.parent
    while p != root:
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise ValueError(f'Unsafe installation parent: {p}')
        p = p.parent


def check_writable_parent(path):
    p = path.parent
    while not p.exists():
        p = p.parent
    if not os.access(p, os.W_OK | os.X_OK):
        raise ValueError(f'No write access to installation directory: {p}')


def patch(data, name, patchfile):
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / name
        file.write_bytes(data)
        result = subprocess.run(['patch', '--batch', '--forward', '-F', '0', '-p1'],
                                cwd=tmp, input=patchfile.read_bytes(), capture_output=True)
        if result.returncode:
            raise ValueError(f'Cannot apply {patchfile.name}: {result.stdout.decode()}')
        return file.read_bytes()


def put(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.bdpe-', dir=path.parent)
    tmp = Path(name)
    os.close(fd)
    try:
        if entry['kind'] == 'link':
            tmp.unlink()
            tmp.symlink_to(entry['target'])
        else:
            tmp.write_bytes(base64.b64decode(entry['data']))
            tmp.chmod(entry['mode'])
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def entry(data):
    return dict(kind='file', mode=0o644, data=base64.b64encode(data).decode())


def digest(data):
    return sha256(data).hexdigest() if data is not None else None


def source_payload(web, include_kapat_web):
    """Read build inputs. Used in development and when packaging a release."""
    source = ROOT / 'klipper'
    upstream = ROOT / 'upstream'
    for line in (ROOT / 'upstream.lock').read_text().splitlines():
        name, _, rev = line.split()
        if name not in ('klipper', 'bd_pressure', 'KAPAT'):
            continue
        cmd = ['git', '-C', str(upstream / name)]
        head = subprocess.run(cmd + ['rev-parse', 'HEAD'], capture_output=True, text=True)
        dirty = subprocess.run(cmd + ['diff', 'HEAD', '--quiet'], capture_output=True)
        if head.stdout.strip() != rev or dirty.returncode:
            raise ValueError(f'Need unmodified pinned checkout for {name}; run scripts/fetch-upstreams.sh')
    pinned = upstream / 'klipper/klippy/extras/load_cell.py'
    core = pinned.read_bytes()
    files = {}

    def add(group, name, data, original=None):
        files[group + '/' + str(name)] = data, digest(original)

    add('host', 'load_cell.py', patch(core, 'load_cell.py', source / 'load-cell.patch'), core)
    bd = upstream / 'bd_pressure/klipper'
    for name in ('bdpressure.py', 'bdp_guard.py', 'bdpressure_check.py', 'bdpressure_usb.py',
                 'bdpressure_adc.py', 'bdp_transport.py'):
        original = (bd / name).read_bytes() if (bd / name).is_file() else None
        data = ((source / name).read_bytes() if (source / name).is_file() else original)
        patches = {'bdpressure.py': 'bdpressure-exclusive.patch',
                   'bdp_guard.py': 'guard-priority.patch',
                   'bdpressure_check.py': 'check-arbitration.patch'}
        if name in patches:
            data = patch(data, name, source / patches[name])
        add('host', name, data, original)
    kapat = upstream / 'KAPAT/klipper_extras/kapat'
    for path in sorted(kapat.glob('*.py')):
        original = path.read_bytes()
        data = patch(original, path.name, source / 'kapat-quality.patch') if path.name == '__init__.py' else original
        add('host', Path('kapat') / path.name, data, original)
    if web:
        for path in sorted((ROOT / 'web').glob('*')):
            if path.is_file():
                add('web', Path('bdpressure') / path.name, path.read_bytes())
        if include_kapat_web:
            # Stage upstream JS/CSS unchanged. Add a tiny same-origin adapter
            # to the HTML shell (the corresponding Vue source is not published).
            dist = upstream / 'KAPAT/web-dist'
            for path in sorted(dist.rglob('*')):
                if path.is_file():
                    data = path.read_bytes()
                    if path == dist / 'index.html':
                        data = data.replace(b'</head>', b'<script src="/kapat/bdpe-origin.js"></script></head>', 1)
                    add('web', Path('kapat') / path.relative_to(dist), data)
            shim = ROOT / 'web-kapat/bdpe-origin.js'
            add('web', Path('kapat') / shim.name, shim.read_bytes())
    return files


def release_payload(web, include_kapat_web):
    root = ROOT / 'release'
    index = json.loads((root / 'printer-payload.json').read_text())
    files = {}
    for name, info in index.items():
        group, _, relative = name.partition('/')
        parts = Path(relative).parts
        if (group not in ('host', 'web') or not parts or '..' in parts
                or Path(relative).is_absolute()):
            raise ValueError(f'Unexpected release payload path: {name}')
        if group == 'web' and (not web or (parts[0] == 'kapat' and not include_kapat_web)):
            continue
        data = (root / name).read_bytes()
        if digest(data) != info['sha256']:
            raise ValueError(f'Release payload checksum failed: {name}')
        files[name] = data, info['original_sha256']
    if 'host/load_cell.py' not in files:
        raise ValueError('No native load-cell patch in release payload')
    return files


def manifest(klipper, web, include_kapat_web, packaged=False):
    extras = klipper / 'klippy/extras'
    if not (extras / 'load_cell.py').is_file():
        raise ValueError(f'Native load_cell.py not present: {extras}')
    payload = (release_payload if packaged else source_payload)(web, include_kapat_web)
    files = {}
    for name, (data, original) in payload.items():
        group, relative = name.split('/', 1)
        dest_root = klipper if group == 'host' else web
        path = (extras if group == 'host' else web) / relative
        verify_parent(dest_root, path)
        check_writable_parent(path)
        if path.is_symlink() and (not path.is_file() or original is None):
            raise ValueError(f'Unexpected symbolic link: {path}')
        if path.exists() and (not path.is_file() or original is None or digest(path.read_bytes()) != original):
            raise ValueError(f'Unrecognized existing file (not modified): {path}')
        files[str(path)] = {'before': read_backup(path), 'after': entry(data)}
    return files


def restore(paths):
    for name, state in reversed(list(paths.items())):
        path = Path(name)
        before, after = state['before'], state['after']
        if read_backup(path) == before:
            continue
        if read_backup(path) != after:
            raise ValueError(f'Restore would overwrite changes: {path}')
        if before['kind'] == 'missing':
            path.unlink()
        else:
            put(path, before)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'uninstall', 'rollback'))
    parser.add_argument('--klipper-dir', type=Path, required=True)
    parser.add_argument('--web-dir', type=Path)
    parser.add_argument('--no-kapat-web', action='store_true')
    parser.add_argument('--dry-run', action='store_true', help='check compatibility and paths without writing')
    parser.add_argument('--release-payload', action='store_true', help='use prebuilt modules and frontend from release bundle')
    args = parser.parse_args()
    klipper = args.klipper_dir.resolve()
    web = args.web_dir.resolve() if args.web_dir else None
    state = klipper / '.bdpe-integration.json'
    if state.is_symlink():
        parser.error(f'State must not be a symlink: {state}')
    try:
        if state.exists():
            session = json.loads(state.read_text())
            for name, file in session['files'].items():
                path = Path(name)
                root = klipper if path.is_relative_to(klipper) else Path(session['web'])
                if not path.is_relative_to(root) or path == root:
                    raise ValueError(f'Unexpected path in state: {path}')
                verify_parent(root, path)
                current = read_backup(path)
                if current not in (file['before'], file['after']):
                    raise ValueError(f'File changed after install: {path}')
            if args.action == 'install':
                if (session['web'] != (str(web) if web else None)
                        or session['kapat_web'] == args.no_kapat_web):
                    raise ValueError('Options changed; uninstall before reinstalling')
                if args.dry_run:
                    print('Preflight passed: existing installation verified.')
                    return
                for name, file in session['files'].items():
                    if read_backup(Path(name)) != file['after']:
                        put(Path(name), file['after'])
                print('Installation already present; verified/resumed.')
            else:
                if args.dry_run:
                    print('Preflight passed: existing installation can be restored.')
                    return
                restore(session['files'])
                state.unlink()
                print('Pre-install files restored. No services changed.')
        elif args.action == 'install':
            check_writable_parent(state)
            files = manifest(klipper, web, not args.no_kapat_web, args.release_payload)
            if args.dry_run:
                print(f'Preflight passed: {len(files)} compatible files. Nothing was modified.')
                return
            session = dict(web=str(web) if web else None, kapat_web=not args.no_kapat_web, files=files)
            fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'w') as handle:
                json.dump(session, handle)
            try:
                for name, file in files.items():
                    put(Path(name), file['after'])
            except (OSError, ValueError):
                restore(files)
                state.unlink()
                raise
            print(f'Installed {len(files)} files; backup manifest: {state}. No services changed.')
        else:
            print('Not installed; nothing to restore.')
    except (OSError, ValueError) as e:
        parser.exit(1, f'bdpressure installer: {e}\n')


if __name__ == '__main__':
    main()
