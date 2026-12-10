# SPDX-License-Identifier: GPL-3.0-or-later
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.geteuid() == 0, reason='printer installer deliberately rejects sudo/root')
def test_packaged_printer_installer_no_git_or_live_services(tmp_path):
    release = ROOT / 'release/bdpressureE-1.1.0-local.tar.gz'
    if not release.exists():
        pytest.skip('build the local release with scripts/package-release.sh')
    bundle = tmp_path / 'transferred'
    bundle.mkdir()
    with tarfile.open(release) as archive:
        archive.extractall(bundle, filter='data')
    assert not (bundle / 'upstream').exists()
    checkout = tmp_path / 'printer klipper'
    extras = checkout / 'klippy/extras'
    extras.mkdir(parents=True)
    core = ROOT / 'upstream/klipper/klippy/extras/load_cell.py'
    guard = ROOT / 'upstream/bd_pressure/klipper/bdp_guard.py'
    load_cell = extras / 'load_cell.py'
    load_cell.write_bytes(core.read_bytes())
    load_cell.chmod(0o640)
    inherited = tmp_path / 'previous-guard.py'
    inherited.write_bytes(guard.read_bytes())
    (extras / 'bdp_guard.py').symlink_to(inherited)
    www = tmp_path / 'web server'
    www.mkdir()
    (www / 'index.html').write_text('existing Fluidd files')
    fake = tmp_path / 'bin'
    fake.mkdir()
    fake_systemctl = fake / 'systemctl'
    fake_systemctl.write_text('''#!/bin/sh
[ "$1" = show ] && [ "$3" = --value ] && [ "$4" = -- ] && [ "$5" = 'klipper-test.service' ] || exit 9
case "$2" in
    --property=LoadState) echo "${TEST_LOAD:-loaded}" ;;
    --property=ActiveState) echo "${TEST_ACTIVE:-inactive}" ;;
    *) exit 9 ;;
esac
''')
    fake_systemctl.chmod(0o755)
    # Stub git/patch to throw if development tools ever become required again.
    for name in ('git', 'patch'):
        cmd = fake / name
        cmd.write_text('#!/bin/sh\necho unexpected-development-tool-use >&2\nexit 99\n')
        cmd.chmod(0o755)

    def run(action, *flags, active='inactive', loaded='loaded', check=True):
        env = dict(os.environ, PATH=f'{fake}:{os.environ["PATH"]}', TEST_ACTIVE=active, TEST_LOAD=loaded)
        args = [str(bundle / 'scripts/install-printer.sh'), action, '--klipper-dir', str(checkout),
                '--klipper-python', sys.executable, '--klipper-service', 'klipper-test.service',
                '--web-dir', str(www), *flags]
        return subprocess.run(args, cwd=tmp_path, check=check, env=env, capture_output=True, text=True)

    first_check = run('preflight', active='active').stdout
    assert 'Preflight passed' in first_check and '| SciPy:' in first_check
    assert run('install', loaded='not-found', check=False).returncode == 1
    assert 'stop klipper-test.service yourself' in run('install', active='active', check=False).stderr
    assert not (checkout / '.bdpe-integration.json').exists()
    www.chmod(0o555)
    assert 'No write access' in run('preflight', check=False).stderr
    www.chmod(0o755)
    module = bundle / 'release/host/bdpressure_adc.py'
    expected = module.read_bytes()
    module.write_bytes(expected + b'\n# corrupt transfer\n')
    assert 'Release payload checksum failed' in run('preflight', check=False).stderr
    module.write_bytes(expected)
    load_cell.write_text('native interface differs')
    assert 'Unrecognized existing file' in run('preflight', check=False).stderr
    load_cell.write_bytes(core.read_bytes())
    assert 'Installed' in run('install').stdout
    assert (www / 'bdpressure/index.html').is_file() and (www / 'kapat/index.html').is_file()
    assert 'verified/resumed' in run('install').stdout
    assert run('rollback', active='active', check=False).returncode == 1
    assert 'Pre-install files restored' in run('rollback').stdout
    assert not (www / 'bdpressure/index.html').exists()
    assert (www / 'index.html').read_text() == 'existing Fluidd files'
    assert load_cell.read_bytes() == core.read_bytes() and load_cell.stat().st_mode & 0o777 == 0o640
    assert (extras / 'bdp_guard.py').is_symlink()
    assert (extras / 'bdp_guard.py').resolve() == inherited
    assert 'Installed' in run('install', '--no-web').stdout
    assert not (www / 'bdpressure/index.html').exists()
    assert 'Pre-install files restored' in run('rollback').stdout
    prior_kapat = www / 'kapat/index.html'
    prior_kapat.write_text('existing KAPAT UI')
    assert 'Installed' in run('install', '--no-kapat-web').stdout
    assert (www / 'bdpressure/index.html').is_file()
    assert 'Pre-install files restored' in run('rollback').stdout
    assert prior_kapat.read_text() == 'existing KAPAT UI'

    # A usable Klipper venv can supply the installer interpreter too.
    sys_python = fake / 'python3'
    sys_python.write_text('#!/bin/sh\nexit 1\n')
    sys_python.chmod(0o755)
    assert 'Preflight passed' in run('preflight', '--no-web').stdout
