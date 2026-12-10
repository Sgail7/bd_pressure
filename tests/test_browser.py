# SPDX-License-Identifier: GPL-3.0-or-later
import csv
import re

from playwright.sync_api import expect, sync_playwright
import pytest

from tests.test_integration import query, until
from virtual.printer import Printer, ROOT

pytestmark = pytest.mark.skipif(not (ROOT / 'build/live-klipper/out/klipper.elf').is_file(),
                                reason='run scripts/build-virtual.sh')


def test_built_live_calibration_kapat_and_disconnect(tmp_path):
    shots = ROOT / 'build/screenshots'
    shots.mkdir(parents=True, exist_ok=True)
    with Printer(tmp_path / 'printer', rate=600) as v, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1320, 'height': 980}, accept_downloads=True)
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
        page.on('dialog', lambda dialog: dialog.accept())
        page.goto(v.url + '/bdpressure/')
        expect(page.locator('#connection')).to_contain_text('Streaming', timeout=9000)
        expect(page.locator('#simulation')).to_be_visible()
        expect(page.locator('#readings')).to_contain_text('-89', timeout=5000)
        page.get_by_label('Theme').select_option('dark')
        page.get_by_label('Trace').select_option('force')
        page.get_by_role('button', name='Freeze graph').click()
        expect(page.get_by_role('button', name='Resume graph')).to_be_visible()
        page.get_by_role('button', name='Resume graph').click()
        page.get_by_role('button', name='Start recording').click()
        page.wait_for_function("document.querySelector('#record-state').textContent.match(/Recording [1-9][0-9]{2}/)")
        page.get_by_role('button', name='Stop recording').click()
        with page.expect_download() as download:
            page.get_by_role('button', name='Export CSV').click()
        with download.value.path().open() as fp:
            rows = list(csv.DictReader(fp))
        assert len(rows) >= 100
        assert all(abs(int(row['counts']) + 90000) < 650 for row in rows)
        assert rows[0]['capture_fault'] == '0'
        page.screenshot(path=shots / 'live-dark.png', full_page=True)
        page.get_by_role('link', name='Diagnostics', exact=True).click()
        expect(page.locator('#diag')).to_contain_text('128×')
        expect(page.locator('#diag')).to_contain_text('bdp-usb-1.1.0')
        page.wait_for_function("Number(document.querySelector('#spectrum').dataset.points) >= 32")
        page.screenshot(path=shots / 'diagnostics-dark.png', full_page=True)
        page.get_by_role('link', name='Calibration', exact=True).click()
        page.get_by_role('button', name='Temporary tare').click()
        expect(page.locator('#action')).to_contain_text('completed')
        page.get_by_role('button', name='Start calibration', exact=True).click()
        expect(page.locator('#action')).to_contain_text('LOAD_CELL_CALIBRATE completed')
        page.get_by_role('button', name='Capture zero').click()
        expect(page.locator('#action')).to_contain_text('TARE completed')
        page.get_by_role('button', name='Abort').click()
        expect(page.locator('#action')).to_contain_text('ABORT completed')
        page.screenshot(path=shots / 'calibration-dark.png', full_page=True)
        page.get_by_role('link', name=re.compile('PA tuning')).click()
        expect(page.get_by_text('idle', exact=True)).to_be_visible(timeout=10000)
        expect(page.get_by_role('button', name='Start calibration')).to_be_enabled()
        for label, value in [('K min', '.02'), ('K max', '.06'), ('K step (stop tolerance)', '.008'),
                             ('Cycles', '3'), ('Slow flow', '1'), ('Fast flow', '5'),
                             ('Slow leg time', '.22'), ('Fast leg time', '.18')]:
            field = page.get_by_label(label, exact=True)
            field.fill(value)
            field.press('Tab')
        start = page.get_by_role('button', name='Start calibration')
        start.click()
        expect(page.get_by_text(re.compile(r'^Fit comparison$', re.I))).to_be_visible(timeout=23000)
        assert query(v, 'extruder')['pressure_advance'] == .013
        last = query(v, 'kapat')['last']
        assert last['k_opt'] == pytest.approx(.040, abs=.004) and not last['applied']
        page.screenshot(path=shots / 'kapat-sweep.png', full_page=True)
        field = page.get_by_label('PA', exact=True)
        field.fill(f"{last['k_opt']:.6f}")
        field.press('Tab')
        page.get_by_label('Type', exact=True).fill('PLA')
        page.get_by_label('Brand', exact=True).fill('Simulated')
        page.get_by_role('button', name='Save', exact=True).first.click()
        page.get_by_role('button', name='Apply', exact=True).click()
        until(lambda: abs(query(v, 'extruder')['pressure_advance'] - last['k_opt']) < 1.e-6)
        start.click()
        cancel = page.get_by_role('button', name=re.compile('cancel', re.I))
        expect(cancel).to_be_enabled(timeout=5000)
        cancel.click()
        until(lambda: query(v, 'kapat')['activity']['state'] == 'idle')
        assert abs(query(v, 'extruder')['pressure_advance'] - last['k_opt']) < 1.e-6
        page.goto(v.url + '/bdpressure/')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.get_by_label('Theme').select_option('light')
        expect(page.locator('#connection')).to_contain_text('Streaming', timeout=9000)
        assert page.evaluate('document.documentElement.scrollWidth') <= 390
        page.screenshot(path=shots / 'live-mobile-light.png', full_page=True)
        v.sensor.disconnected = True
        expect(page.locator('#connection')).not_to_contain_text('Streaming', timeout=5000)
        expect(page.get_by_role('button', name='Start recording')).to_be_disabled()
        assert not errors, errors
        browser.close()
