#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check or install dependencies using Klipper's own Python interpreter."""
import argparse
from importlib import metadata, util
from pathlib import Path
import subprocess
import sys
import tempfile


REQUIREMENTS = {'pyserial': 'pyserial==3.4', 'numpy': 'numpy', 'scipy': 'scipy'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'install'))
    parser.add_argument('--wheelhouse', type=Path)
    args = parser.parse_args()
    if sys.version_info < (3, 9):
        parser.error('Klipper Python 3.9+ required; found ' + sys.version.split()[0])
    if args.wheelhouse is not None and not args.wheelhouse.is_dir():
        parser.error(f'Wheelhouse not found: {args.wheelhouse}')
    print(f'Klipper Python: {sys.version.split()[0]} {sys.executable}', flush=True)
    versions, missing = {}, []
    for name, spec in REQUIREMENTS.items():
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            missing.append(spec)
    if missing:
        print('Missing Klipper dependencies: ' + ', '.join(missing), flush=True)
        if sys.prefix == getattr(sys, 'real_prefix', sys.base_prefix):
            parser.error('Refusing to install into system Python. Select the Klipper virtualenv with --klipper-python.')
        if args.action == 'check':
            print('Install will add these to the Klipper virtualenv. Preflight made no changes.')
            return
        try:
            if util.find_spec('pip') is None:
                subprocess.run([sys.executable, '-B', '-m', 'ensurepip'], check=True)
            with tempfile.TemporaryDirectory(prefix='bdpe-deps-') as tmp:
                constraints = Path(tmp) / 'existing.txt'
                constraints.write_text(''.join(f'{k}=={v}\n' for k, v in versions.items()))
                cmd = [sys.executable, '-B', '-m', 'pip', '--disable-pip-version-check',
                       'install', '--no-input', '--no-compile', '--only-binary=:all:',
                       '--no-user', '--prefix', sys.prefix, '--constraint', str(constraints)]
                if args.wheelhouse is not None:
                    cmd += ['--no-index', '--find-links', str(args.wheelhouse)]
                subprocess.run(cmd + missing, check=True)
        except subprocess.CalledProcessError:
            parser.exit(1, 'Could not install Klipper dependencies. See the pip error above. '
                        'Check network/wheel availability or use --wheelhouse. Klipper files were not changed.\n')
    try:
        import numpy
        import scipy
        import serial
        from scipy.signal import correlate, correlation_lags, detrend
        from serial import Serial
        print('| pyserial:', serial.VERSION, '| NumPy:', numpy.__version__, '| SciPy:', scipy.__version__)
    except (ImportError, OSError, ValueError, AttributeError) as exc:
        parser.exit(1, f'Klipper dependency import failed: {exc}\n'
                    'Existing packages were not upgraded. Check the Klipper virtualenv.\n')


if __name__ == '__main__':
    main()
