#!/usr/bin/env python3
"""Real Klipper integration plus Orca 2.5.3 export round-trip. No printer I/O."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

REPO = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--workspace',type=Path,default=REPO/'.local-virtual')
parser.add_argument('--skip-orca',action='store_true')
args = parser.parse_args(); workspace = args.workspace.resolve()
klipper = workspace/'vendor/klipper'; results = workspace/'virtual/results'; results.mkdir(parents=True,exist_ok=True)
(workspace/'tmp').mkdir(exist_ok=True)
env = dict(os.environ, BDP_KLIPPER_DIR=str(klipper), TMPDIR=str(workspace/'tmp'))
subprocess.run([sys.executable,'-m','unittest','discover','-s',str(REPO/'tests'),'-v'],env=env,cwd=REPO,
               stdout=(results/'unit-tests.log').open('w'),stderr=subprocess.STDOUT,check=True)
print('PASS unit/native tests')

def run(name,text,adaptive=False,bad=False):
    config = (REPO/'experiments/virtual/printer.cfg').read_text()
    config = config.replace('output_directory: ./virtual/results/exports','output_directory: '+str(results/name/'exports'))
    folder = results/name; folder.mkdir(exist_ok=True)
    # Unique output directory per run prevents a prior success hiding a failed export.
    if (folder/'exports').exists(): shutil.rmtree(folder/'exports')
    cfg = folder/'printer.cfg'; cfg.write_text(config)
    gcode = folder/'input.gcode'; gcode.write_text(text)
    log = folder/'klippy.log'
    if log.exists(): log.unlink()
    case_env = dict(env)
    case_env.pop('BDP_VIRTUAL_BAD_WINDOW',None); case_env.pop('BDP_VIRTUAL_ADAPTIVE_CURVE',None)
    if adaptive: case_env['BDP_VIRTUAL_ADAPTIVE_CURVE']='1'
    if bad: case_env['BDP_VIRTUAL_BAD_WINDOW']='1'
    proc = subprocess.run([sys.executable,str(REPO/'experiments/virtual/run_klipper.py'),str(cfg),
        '-i',str(gcode),'-o',str(folder/'mcu.bin'),'-d',str(REPO/'experiments/virtual/stm32f103.dict'),'-l',str(log)],
        cwd=workspace,env=case_env,stdout=(folder/'console.log').open('w'),stderr=subprocess.STDOUT,timeout=90)
    output = log.read_text()
    if bad:
        assert 'PA not accepted' in output, output[-3000:]
        assert 'pressure_advance: 0.042000' in output
        assert not list((folder/'exports').glob('*.txt'))
        reports = [json.loads(f.read_text()) for f in (folder/'exports').glob('*.json')]
        assert any(r.get('state')=='failed' for r in reports)
    else:
        assert proc.returncode==0 and 'Internal error' not in output and 'Config error' not in output,output[-3000:]
        assert 'Virtual state assertions passed' in output,output[-3000:]
    print('PASS '+name)
    return folder,output

pa = (REPO/'experiments/virtual/pa.gcode').read_text()+'VIRTUAL_ASSERT_STATE PA=.046\n'
run('single_pa',pa)
adaptive = (REPO/'experiments/virtual/adaptive.gcode').read_text()
folder,output = run('adaptive',adaptive,True)
full = adaptive.replace('FLOWS=4,8 ACCELS=1000,2000','FLOWS=4,8,12,16 ACCELS=1000,2000,4000')
full_folder,_ = run('adaptive_full',full,True)
run('adaptive_failed',adaptive.replace('MATERIAL=PLA','MATERIAL=FAILED'),True,True)
run('sensor_features',(REPO/'experiments/virtual/features.gcode').read_text())

if not args.skip_orca:
    # Fetch unmodified exact Orca 2.5.3 sources only for this isolated test build.
    rev='40c05129f566f3aef354ef4f9a6b3761fc678365'
    src=workspace/'reference/orca-2.5.3'; src.mkdir(parents=True,exist_ok=True)
    files=['AdaptivePAInterpolator.cpp','AdaptivePAInterpolator.hpp','PchipInterpolatorHelper.cpp','PchipInterpolatorHelper.hpp']
    for name in files:
        path=src/name
        if not path.exists():
            url='https://raw.githubusercontent.com/SoftFever/OrcaSlicer/'+rev+'/src/libslic3r/GCode/'+name
            path.write_bytes(urllib.request.urlopen(url,timeout=30).read())
    nested=src/'include/libslic3r/GCode'; nested.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(src/'PchipInterpolatorHelper.hpp',nested/'PchipInterpolatorHelper.hpp')
    executable=results/'validate-orca'
    subprocess.run(['g++','-std=c++17','-I'+str(src),'-I'+str(src/'include'),str(REPO/'experiments/validate_orca.cpp'),
                    str(src/'AdaptivePAInterpolator.cpp'),str(src/'PchipInterpolatorHelper.cpp'),'-o',str(executable)],check=True)
    for path in [next((folder/'exports').glob('*.txt')),next((full_folder/'exports').glob('*.txt'))]:
        subprocess.run([str(executable),str(path)],check=True)
    print('PASS Orca 2.5.3 parser/interpolator')
summary=dict(klipper_revision=subprocess.check_output(['git','-C',str(klipper),'rev-parse','HEAD'],text=True).strip(),
             orca_version='2.5.3',orca_roundtrip=not args.skip_orca,
             unit_tests=int(re.search(r'Ran (\d+) tests',(results/'unit-tests.log').read_text()).group(1)),
             simulated_sensor=True,cases=['single_pa','adaptive','adaptive_full','adaptive_failed','sensor_features'])
(results/'summary.json').write_text(json.dumps(summary,indent=2))
print('Results: '+str(results))
