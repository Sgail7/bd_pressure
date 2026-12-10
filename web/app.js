/* SPDX-License-Identifier: GPL-3.0-or-later */
const $ = id => document.getElementById(id);
const pages = ['live', 'diagnostics', 'calibration'];
const labels = {counts: 'ADC counts', relative: 'Relative counts', force: 'Force (g)'};
let status = {}, samples = [], frozen = null, captured = [], recording = false, captureBad = false;
let connected = false, socket = null, opening = false, lastData = 0, busy = false;
let apiKey = '', pollRunning = false, err = '';
const maxRecording = 60000;
const n = (value, digits = 0) => Number.isFinite(value) ? value.toFixed(digits) : '—';
const yes = (value, on, off) => value == null ? '—' : value ? on : off;
const rowsFor = (id, pairs) => {
  const root = $(id);
  const values = pairs.map(([label, value]) => {
    const box = document.createElement('div');
    const term = document.createElement('dt'); term.textContent = label;
    const def = document.createElement('dd'); def.textContent = value ?? '—';
    box.append(term, def); return box;
  });
  root.replaceChildren(...values);
};
function tab() {
  const id = location.hash.slice(1);
  const selected = pages.includes(id) ? id : 'live';
  for (const name of pages) {
    $(name).hidden = name !== selected;
    const a = document.querySelector(`a[href="#${name}"]`);
    if (name === selected) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  plot();
}
window.addEventListener('hashchange', tab);
const theme = localStorage.getItem('bdpe-theme');
if (['auto', 'light', 'dark'].includes(theme)) $('theme').value = theme;
$('theme').onchange = () => {
  document.documentElement.dataset.theme = $('theme').value;
  localStorage.setItem('bdpe-theme', $('theme').value);
  plot();
};
document.documentElement.dataset.theme = $('theme').value;

async function rpc(path, body) {
  const headers = apiKey ? {'X-Api-Key': apiKey} : {};
  if (body) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {headers, method: body ? 'POST' : 'GET',
    signal: AbortSignal.timeout(15000), ...(body ? {body: JSON.stringify(body)} : {})});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || `Moonraker HTTP ${response.status}`);
  return data.result;
}
async function openSocket() {
  if (opening || (socket && socket.readyState < WebSocket.CLOSING)) return;
  opening = true;
  try {
    const url = new URL('/klippysocket', location.href);
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    if (apiKey) url.searchParams.set('token', await rpc('/access/oneshot_token'));
    const ws = new WebSocket(url);
    socket = ws;
    ws.onopen = () => ws.send(JSON.stringify({id: 1, method: 'load_cell/dump_force',
      params: {load_cell: 'load_cell', response_template: {method: 'bdpressure_samples'}}}));
    ws.onmessage = event => {
      if (socket !== ws) return;
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.error) { err = msg.error.message || 'Load-cell subscription unavailable'; ws.close(); return; }
      if (msg.method !== 'bdpressure_samples') return;
      const data = msg.params;
      if (recording && (data.errors !== recordErrors[0] || data.overflows !== recordErrors[1])) captureBad = true;
      if (Array.isArray(data.data) && data.data.length) {
        const rows = data.data.filter(row => Number.isFinite(row[0]) && Number.isFinite(row[2]));
        if (!rows.length) return;
        lastData = performance.now();
        samples.push(...rows);
        samples = samples.filter(row => row[0] >= samples.at(-1)[0] - 8.2).slice(-5200);
        if (recording) {
          captured.push(...rows.slice(0, maxRecording - captured.length));
          if (captured.length >= maxRecording) stopRecording('Row limit reached');
        }
      }
    };
    ws.onclose = () => {
      if (socket !== ws) return;
      socket = null; lastData = 0; samples = []; frozen = null;
      if (recording) { captureBad = true; stopRecording('Connection closed'); }
    };
  } catch (e) { err = e.message; } finally { opening = false; }
}
$('reconnect').onclick = () => {
  apiKey = $('key').value.trim(); $('key').value = '';
  socket?.close(); err = ''; refresh();
};
const healthy = () => connected && status.load_cell?.healthy === true && lastData > 0 && performance.now() - lastData < 500;
function render() {
  const d = status.load_cell || {}, hot = status.extruder || {}, latest = samples.at(-1);
  const good = healthy(), sample = good ? latest : null;
  $('simulation').hidden = !hot.simulation;
  $('connection').dataset.ok = good;
  $('connection').textContent = good ? `Streaming · ${n(d.actual_sps, 1)} samples/s · clock ±${n(d.clock_error_ms, 2)} ms`
    : (!connected ? `Disconnected${err ? ': ' + err : ''}` : (d.error || err || 'Waiting for fresh load-cell data'));
  const scaledRaw = good ? d.scaled_raw : null;
  rowsFor('readings', [
    ['ADC counts', n(sample?.[2])], ['Relative counts', n(sample?.[3] == null ? null : sample[2] - sample[3])],
    ['Force', sample?.[1] == null ? '—' : `${n(sample[1], 2)} g / ${n(sample[1] * .00980665, 3)} N`],
    ['Tare counts', n(d.tare_counts)], ['Legacy scaled ADC', n(scaledRaw)],
    ['Probe output', yes(d.probe_triggered, 'Triggered', 'Open')],
    ['Guard / load check', `${yes(d.guard_armed, 'Armed', 'Off')} / ${yes(d.load_check_active, 'Running', 'Off')}`],
    ['Hotend / extrusion', connected && hot.temperature != null ? `${n(hot.temperature, 1)} °C / ${n(status.motion_report?.live_extruder_velocity, 2)} mm/s` : '—'],
    ['Pressure advance', connected ? n(hot.pressure_advance, 5) : '—'],
  ]);
  rowsFor('diag', [
    ['Firmware', d.build], ['Protocol / baud', d.protocol ? `${d.protocol} / ${d.baud}` : '—'],
    ['ADC registers', d.adc_config?.map(x => x.toString(16).padStart(2, '0')).join(' ')], ['Gain', d.gain ? `${d.gain}×` : '—'],
    ['ADC / stream rate', d.adc_sps ? `${d.adc_sps} / ${d.configured_sps} SPS` : '—'],
    ['Stream missing / bad CRC', `${n(d.missing_samples)} / ${n(d.bad_stream_packets)}`],
    ['Firmware / host drops', `${n(d.firmware_drops)} / ${n(d.host_drops)}`],
    ['ADC timing / saturation', `${n(d.adc_gaps)} / ${n(d.saturation)}`],
    ['UART errors / TX drops', `${n(d.uart_errors)} / ${n(d.uart_tx_drops)}`],
    ['Acquisition age', d.sample_age_ms == null ? '—' : `${n(d.sample_age_ms, 1)} ms`],
    ['Clock drift', d.clock_drift_ppm == null ? '—' : `${n(d.clock_drift_ppm, 1)} ppm`],
    ['Clock bracket / uncertainty', d.clock_bracket_ms == null ? '—' : `${n(d.clock_bracket_ms, 2)} / ${n(d.clock_error_ms, 2)} ms`],
    ['Last acquisition fault', d.last_fault || '—'], ['Recent noise (std / p-p)', noiseLabel],
  ]);
  const active = status.print_stats?.state, cap = status.kapat?.activity?.state;
  for (const button of document.querySelectorAll('[data-command]'))
    button.disabled = busy || !good || d.guard_armed || d.load_check_active || ['printing', 'paused'].includes(active) || (cap && cap !== 'idle');
  $('record').disabled = !healthy() && !recording;
  if (recording) $('record-state').textContent = `Recording ${captured.length}/${maxRecording}${captureBad ? ' · data fault' : ''}`;
}
async function refresh() {
  if (pollRunning) return;
  pollRunning = true;
  try {
    status = (await rpc('/printer/objects/query?load_cell&extruder&motion_report&print_stats&kapat')).status;
    connected = Boolean(status.load_cell);
    if (!connected) err = 'No [load_cell] object';
    else await openSocket();
  } catch (e) {
    status = {}; connected = false; err = e.message;
    if (recording) { captureBad = true; stopRecording('Backend unavailable'); }
  } finally { pollRunning = false; render(); }
}
let recordErrors = [];
function stopRecording(reason) {
  recording = false;
  $('record').textContent = 'Start recording';
  $('export').disabled = !captured.length;
  $('record-state').textContent = `${reason}: ${captured.length} rows${captureBad ? ' · incomplete/invalid timing' : ''}`;
}
$('record').onclick = () => {
  if (recording) { stopRecording('Recorded'); return; }
  if (!healthy()) return;
  recording = true; captureBad = false; captured = [];
  recordErrors = [status.load_cell.errors, status.load_cell.overflows];
  $('record').textContent = 'Stop recording'; $('export').disabled = true; render();
};
$('export').onclick = () => {
  const csv = `print_time_s,force_g,counts,tare_counts,relative_counts,capture_fault\n${captured.map(
    ([t, f, c, z]) => [t, f, c, z, z == null ? '' : c - z, Number(captureBad)].join(',')).join('\n')}\n`;
  const url = URL.createObjectURL(new Blob([csv], {type: 'text/csv'}));
  const link = document.createElement('a'); link.href = url; link.download = 'bdpressure-force.csv'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
};
$('freeze').onclick = () => {
  frozen = frozen ? null : samples.slice();
  $('freeze').textContent = frozen ? 'Resume graph' : 'Freeze graph'; plot();
};
for (const id of ['trace', 'window']) $(id).onchange = plot;
for (const button of document.querySelectorAll('[data-command]')) {
  button.onclick = async () => {
    if (busy || button.disabled) return;
    let script = button.dataset.command;
    if (script === 'CALIBRATE') {
      const grams = $('grams').valueAsNumber;
      if (!Number.isFinite(grams) || grams < 50 || grams > 25000) { $('action').textContent = 'Enter 50–25,000 g as required by Klipper.'; return; }
      script += ` GRAMS=${grams.toFixed(3)}`;
    }
    if (script === 'ACCEPT' && !confirm('Apply reviewed calibration to Klipper? Configuration will not be saved automatically.')) return;
    busy = true; $('action').textContent = `Running ${script}…`; render();
    try {
      await rpc('/printer/gcode/script', {script});
      $('action').textContent = `${script} completed. Review console output.`;
      const store = await rpc('/server/gcode_store?count=10');
      $('console').textContent = store.gcode_store.map(item => item.message).join('\n');
    } catch (e) { $('action').textContent = e.message; }
    finally { busy = false; refresh(); }
  };
}

function draw(id, values, title, loX, hiX, bars = false) {
  const el = $(id), w = el.clientWidth, h = el.clientHeight;
  if (!w || !h) return;
  el.dataset.points = String(values.length);
  const scale = Math.min(devicePixelRatio || 1, 2);
  if (el.width !== Math.round(w * scale) || el.height !== Math.round(h * scale)) {
    el.width = Math.round(w * scale); el.height = Math.round(h * scale);
  }
  const ctx = el.getContext('2d'); ctx.setTransform(scale, 0, 0, scale, 0, 0); ctx.clearRect(0, 0, w, h);
  const css = getComputedStyle(el); const left = 61, bottom = h - 25;
  ctx.font = '12px system-ui'; ctx.fillStyle = css.getPropertyValue('--muted');
  if (!values.length || !(hiX > loX)) { ctx.fillText('Waiting for valid acquisition', 12, 29); return; }
  const ys = values.map(v => v[1]);
  let loY = bars ? 0 : Math.min(...ys), hiY = Math.max(...ys);
  if (hiY <= loY) { hiY += 1; loY -= 1; }
  ctx.fillText(title, left, 12);
  for (let i = 0; i <= 4; i++) {
    const y = 20 + i * (bottom - 20) / 4;
    const tick = hiY - i * (hiY - loY) / 4;
    ctx.fillText(Math.abs(tick) >= 10000 ? tick.toExponential(1) : n(tick, 1), 1, y + 4);
    ctx.strokeStyle = css.getPropertyValue('--border'); ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(w - 5, y); ctx.stroke();
  }
  ctx.fillText(n(loX, 2), left, h - 5); ctx.fillText(n(hiX, 2), w - 45, h - 5);
  ctx.strokeStyle = ctx.fillStyle = css.getPropertyValue('--accent');
  const span = w - left - 8;
  let last = null; ctx.beginPath();
  for (const [x, y] of values) {
    const px = left + span * (x - loX) / (hiX - loX);
    const py = bottom - (bottom - 20) * (y - loY) / (hiY - loY);
    if (bars) ctx.fillRect(px, py, Math.max(2, span / values.length - 2), bottom - py);
    else if (last == null || (id === 'wave' && x - last > .05)) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
    last = x;
  }
  if (!bars) ctx.stroke();
}
let noiseLabel = '—';
function plot() {
  if (!$('live').hidden) {
    const rows = frozen || (healthy() ? samples : []), trace = $('trace').value, windowSize = Number($('window').value);
    const end = rows.at(-1)?.[0] || 0;
    const pts = rows.filter(r => r[0] >= end - windowSize).map(([t, f, c, z]) => [
      t - end, trace === 'counts' ? c : trace === 'force' ? f : z == null ? null : c - z]);
    draw('wave', pts.filter(p => Number.isFinite(p[1])), `${labels[trace]} · seconds before latest${frozen ? ' (frozen)' : ''}`, -windowSize, 0);
  }
}
function diagnostics() {
  if ($('diagnostics').hidden) return;
  const source = healthy() ? samples.slice(-530) : [];
  const dt = source.slice(1).map((row, i) => (row[0] - source[i][0]) * 1000).filter(x => x > 0);
  if (!dt.length) { noiseLabel = '—'; draw('interval', [], '', 0, 1); draw('spectrum', [], '', 0, 1); return; }
  const min = Math.min(...dt), max = Math.max(...dt), width = Math.max((max - min) / 24, .001);
  const bins = Array.from({length: 24}, (_, i) => [min + width * i, 0]);
  for (const x of dt) bins[Math.min(23, Math.floor((x - min) / width))][1]++;
  draw('interval', bins, 'Print timestamp interval (ms)', min, min + width * bins.length, true);
  const period = 1 / (status.load_cell.actual_sps || status.load_cell.sample_rate || 400);
  let first = source.length - 1;
  while (first > 0 && source[first][0] - source[first - 1][0] <= 1.4 * period && source[first][0] > source[first - 1][0]) first--;
  const count = Math.min(512, 2 ** Math.floor(Math.log2(source.length - first)));
  if (count < 64) { noiseLabel = '—'; draw('spectrum', [], '', 0, 1); return; }
  const series = source.slice(-count), start = series[0][0], step = (series.at(-1)[0] - start) / (count - 1);
  let j = 0;
  const y = series.map((_, i) => {
    const target = start + i * step;
    while (j < count - 2 && series[j + 1][0] < target) j++;
    const [t0,, a] = series[j], [t1,, b] = series[j + 1];
    return a + (b - a) * (target - t0) / (t1 - t0);
  });
  const mean = y.reduce((s, x) => s + x, 0) / count;
  noiseLabel = `${n(Math.sqrt(y.reduce((s, x) => s + (x - mean) ** 2, 0) / count), 1)} / ${n(Math.max(...y) - Math.min(...y), 1)} counts`;
  const hann = y.map((_, i) => .5 - .5 * Math.cos(2 * Math.PI * i / (count - 1)));
  const windowPower = hann.reduce((s, x) => s + x*x, 0);
  const centered = y.map((x, i) => (x - mean) * hann[i]);
  const psd = [];
  for (let k = 1; k <= count / 2; k++) {
    let a = 0, b = 0;
    for (let i = 0; i < count; i++) {
      const arg = 2 * Math.PI * k * i / count;
      a += centered[i] * Math.cos(arg); b += centered[i] * Math.sin(arg);
    }
    psd.push([k / (count * step), (k === count / 2 ? 1 : 2) * step * (a*a + b*b) / windowPower]);
  }
  draw('spectrum', psd, 'Counts²/Hz vs frequency (Hz)', 0, .5 / step);
}
tab(); render(); refresh();
setInterval(refresh, 1000);
setInterval(plot, 100);
setInterval(() => { diagnostics(); render(); }, 500);