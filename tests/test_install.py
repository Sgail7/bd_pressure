# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_install_repeated_rollback_and_changed_user_file(tmp_path):
    klipper = tmp_path / 'klipper'
    extras = klipper / 'klippy/extras'
    extras.mkdir(parents=True)
    core = ROOT / 'upstream/klipper/klippy/extras/load_cell.py'
    guard = ROOT / 'upstream/bd_pressure/klipper/bdp_guard.py'
    (extras / 'load_cell.py').write_bytes(core.read_bytes())
    (extras / 'load_cell.py').chmod(0o640)
    (extras / 'bdp_guard.py').symlink_to(guard)
    fluidd = tmp_path / 'ui'
    fluidd.mkdir()
    (fluidd / 'index.html').write_text('unrelated Fluidd file')

    def run(action, *flags, ok=True):
        args = [sys.executable, str(ROOT / 'scripts/install.py'), action, '--klipper-dir', str(klipper), *flags]
        return subprocess.run(args, check=ok, capture_output=True, text=True)

    options = ('--web-dir', str(fluidd))
    assert 'Nothing was modified' in run('install', *options, '--dry-run').stdout
    assert not (extras / 'bdpressure_adc.py').exists()
    run('install', *options)
    assert 'bdpressure_adc' in (extras / 'load_cell.py').read_text()
    assert (fluidd / 'bdpressure/index.html').is_file()
    assert (fluidd / 'kapat/index.html').is_file()
    assert not (extras / 'bdp_guard.py').is_symlink()
    assert 'verified/resumed' in run('install', *options).stdout
    changed = extras / 'bdp_guard.py'
    before = changed.read_bytes()
    changed.write_text('# changed by printer administrator')
    assert run('uninstall', ok=False).returncode == 1
    assert 'bdpressure_adc' in (extras / 'load_cell.py').read_text()
    changed.write_bytes(before)
    run('rollback')
    assert changed.is_symlink() and changed.resolve() == guard
    assert (extras / 'load_cell.py').read_bytes() == core.read_bytes()
    assert (extras / 'load_cell.py').stat().st_mode & 0o777 == 0o640
    assert not (extras / 'bdpressure_adc.py').exists()
    assert (fluidd / 'index.html').read_text() == 'unrelated Fluidd file'
    assert not (fluidd / 'bdpressure/index.html').exists()
    assert 'nothing to restore' in run('uninstall').stdout
    run('install', *options)
    run('uninstall')
    (extras / 'load_cell.py').write_text('# a different Klipper interface')
    assert run('install', *options, ok=False).returncode == 1
    assert not (extras / 'bdpressure_adc.py').exists()
