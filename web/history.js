'use strict';
// The History tab: clock quality over time and signal strength by sky direction.
const HistoryView = (() => {
  const get = id => document.getElementById(id);
  const ink = '#edf6f6', muted = '#abc2ca', grid = '#28444f', series = '#338ced', surface = '#10232b';
  // One hue, dark for weak signals and light for strong ones.
  const ramp = ['#0e3d7e','#0f4a96','#1757ac','#1b64be','#2370cd','#257de0','#338ced',
    '#519ced','#6aabf1','#84b9f3','#9dc8f7','#b6d5f8','#cce3fd'];
  const weakest = 15, strongest = 50;
  const charts = [
    {id:'clock-correction', field:1, seconds:true},
    {id:'clock-rms', field:2, seconds:true},
    {id:'clock-frequency', field:3, unit:'ppm'}
  ];
  let report = null, range = 'day', device = '', timer = null, hover = null, loading = false;

  // Picks one unit for a whole axis from the largest value on it.
  function scaleFor(limit, chart) {
    if (!chart.seconds) return {factor:1, unit:chart.unit};
    for (const [factor, unit] of [[1,'s'],[1e-3,'ms'],[1e-6,'µs'],[1e-9,'ns']]) {
      if (limit >= factor) return {factor, unit};
    }
    return {factor:1e-9, unit:'ns'};
  }
  const tidy = value => Number(value.toPrecision(3)).toString();
  function ticks(low, high, count = 5) {
    const span = high - low, rough = span / count, power = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= rough);
    const out = [];
    for (let v = Math.ceil(low / step) * step; v <= high + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(12)));
    return out;
  }
  function when(seconds, span) {
    const date = new Date(seconds * 1000);
    const clock = date.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
    const day = date.toLocaleDateString([], {month:'short', day:'numeric'});
    return span <= 86400 ? clock : span <= 14 * 86400 ? day + ' ' + clock : day;
  }

  function prepare(canvas, height) {
    const width = canvas.clientWidth, ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    const c = canvas.getContext('2d'); c.scale(ratio, ratio);
    c.font = '12px system-ui';
    return {c, width};
  }

  function drawChart(chart, selected) {
    const canvas = get(chart.id), height = 190, {c, width} = prepare(canvas, height);
    const box = {left:66, right:width - 14, top:12, bottom:height - 26};
    const points = selected.points.filter(p => Number.isFinite(p[chart.field]));
    const end = report.generated, start = end - selected.seconds;
    const summary = get(chart.id + '-summary');
    chart.layout = null;
    if (!points.length) {
      c.fillStyle = muted; c.textAlign = 'center';
      c.fillText('No measurements in this period yet', width / 2, height / 2);
      summary.textContent = '';
      return;
    }
    const values = points.map(p => p[chart.field]);
    let low = Math.min(...values), high = Math.max(...values);
    if (low === high) { const pad = Math.abs(low) * 0.1 || 1e-9; low -= pad; high += pad; }
    const pad = (high - low) * 0.08; low -= pad; high += pad;
    const scale = scaleFor(Math.max(Math.abs(low), Math.abs(high)), chart);
    const marks = ticks(low / scale.factor, high / scale.factor);
    box.left = Math.ceil(Math.max(...marks.map(tick => c.measureText(tidy(tick) + ' ' + scale.unit).width))) + 12;
    const x = t => box.left + (t - start) / (end - start) * (box.right - box.left);
    const y = v => box.bottom - (v - low) / (high - low) * (box.bottom - box.top);
    c.lineWidth = 1; c.textBaseline = 'middle';
    for (const tick of marks) {
      const py = y(tick * scale.factor);
      c.strokeStyle = tick === 0 ? '#41616c' : grid; c.beginPath(); c.moveTo(box.left, py); c.lineTo(box.right, py); c.stroke();
      c.fillStyle = muted; c.textAlign = 'right'; c.fillText(tidy(tick) + ' ' + scale.unit, box.left - 8, py);
    }
    c.textBaseline = 'alphabetic'; c.textAlign = 'center'; c.fillStyle = muted;
    const parts = width < 560 ? 2 : 4;
    for (let i = 0; i <= parts; i++) {
      const t = start + (end - start) * i / parts;
      c.textAlign = i === 0 ? 'left' : i === parts ? 'right' : 'center';
      c.fillText(when(t, selected.seconds), x(t), height - 7);
    }
    // A gap of more than two steps means the collector or Chrony was away: break the line.
    c.strokeStyle = series; c.lineWidth = 2; c.lineJoin = 'round'; c.beginPath();
    let previous = null;
    for (const p of points) {
      const px = x(p[0]), py = y(p[chart.field]);
      if (previous !== null && p[0] - previous <= selected.step * 2.5) c.lineTo(px, py);
      else { c.moveTo(px, py); c.lineTo(px + 0.01, py); }
      previous = p[0];
    }
    c.stroke(); c.lineWidth = 1;
    if (hover && hover.chart === chart.id) {
      const p = hover.point, px = x(p[0]), py = y(p[chart.field]);
      c.strokeStyle = '#7d98a1'; c.beginPath(); c.moveTo(px, box.top); c.lineTo(px, box.bottom); c.stroke();
      c.fillStyle = series; c.strokeStyle = surface; c.lineWidth = 2;
      c.beginPath(); c.arc(px, py, 4.5, 0, 2 * Math.PI); c.fill(); c.stroke(); c.lineWidth = 1;
    }
    const mean = values.reduce((a, b) => a + b, 0) / values.length;
    const show = v => tidy(v / scale.factor) + ' ' + scale.unit;
    summary.textContent = 'Lowest ' + show(Math.min(...values)) + ' · mean ' + show(mean) + ' · highest ' + show(Math.max(...values));
    chart.layout = {points, x, scale, selected};
  }

  function color(strength) {
    const share = Math.min(1, Math.max(0, (strength - weakest) / (strongest - weakest)));
    return ramp[Math.round(share * (ramp.length - 1))];
  }

  function drawSky() {
    const canvas = get('coverage'), size = canvas.clientWidth, {c} = prepare(canvas, size);
    const cx = size / 2, cy = size / 2, radius = Math.max(1, size / 2 - 24);
    const sky = report.sky, cells = sky.devices[device] || [];
    const ring = elevation => radius * (1 - elevation / 90);
    const turn = azimuth => (azimuth - 90) * Math.PI / 180;
    for (const [az, el, mean] of cells) {
      const outer = ring(el * sky.elStep), inner = ring((el + 1) * sky.elStep);
      c.beginPath();
      c.arc(cx, cy, outer, turn(az * sky.azStep), turn((az + 1) * sky.azStep));
      c.arc(cx, cy, inner, turn((az + 1) * sky.azStep), turn(az * sky.azStep), true);
      c.closePath(); c.fillStyle = color(mean); c.fill();
      c.strokeStyle = surface; c.lineWidth = 1; c.stroke();
    }
    c.lineWidth = 1;
    for (const elevation of [0, 30, 60]) {
      c.strokeStyle = elevation ? '#38555f' : '#73988f'; c.beginPath(); c.arc(cx, cy, ring(elevation), 0, 2 * Math.PI); c.stroke();
    }
    c.fillStyle = '#b1c8cf'; c.textAlign = 'center'; c.textBaseline = 'middle';
    for (const [label, az] of [['N',0],['E',90],['S',180],['W',270]]) {
      c.fillText(label, cx + (radius + 12) * Math.cos(turn(az)), cy + (radius + 12) * Math.sin(turn(az)));
    }
    c.textBaseline = 'alphabetic';
    if (!cells.length) { c.fillStyle = muted; c.fillText('No signal reports stored yet', cx, cy); }
    if (hover && hover.chart === 'coverage') {
      const [az, el] = hover.cell, outer = ring(el * sky.elStep), inner = ring((el + 1) * sky.elStep);
      c.beginPath();
      c.arc(cx, cy, outer, turn(az * sky.azStep), turn((az + 1) * sky.azStep));
      c.arc(cx, cy, inner, turn((az + 1) * sky.azStep), turn(az * sky.azStep), true);
      c.closePath(); c.strokeStyle = ink; c.lineWidth = 2; c.stroke(); c.lineWidth = 1;
    }
    const samples = cells.reduce((sum, cell) => sum + cell[3], 0);
    get('coverage-summary').textContent = cells.length
      ? cells.length + ' of ' + (360 / sky.azStep) * (90 / sky.elStep) + ' sky cells have signal reports · ' + samples.toLocaleString() + ' samples'
      : '';
    return {cx, cy, radius};
  }

  function tip(event, lines) {
    const box = get('history-tip');
    box.replaceChildren(...lines.map((line, i) => {
      const row = document.createElement(i ? 'span' : 'strong'); row.textContent = line; return row;
    }));
    box.hidden = false;
    const panel = get('history').getBoundingClientRect();
    const left = Math.min(event.clientX - panel.left + 14, panel.width - box.offsetWidth - 4);
    box.style.left = Math.max(0, left) + 'px';
    box.style.top = (event.clientY - panel.top + 16) + 'px';
  }
  function leave() { hover = null; get('history-tip').hidden = true; draw(); }

  function overChart(chart, event) {
    if (!chart.layout) return;
    const {points, x, scale, selected} = chart.layout;
    const px = event.clientX - get(chart.id).getBoundingClientRect().left;
    const point = points.reduce((best, p) => Math.abs(x(p[0]) - px) < Math.abs(x(best[0]) - px) ? p : best);
    hover = {chart: chart.id, point};
    draw();
    tip(event, [when(point[0], selected.seconds <= 86400 ? 86400 : 14 * 86400),
      tidy(point[chart.field] / scale.factor) + ' ' + scale.unit]);
  }
  function overSky(event) {
    const canvas = get('coverage'), bounds = canvas.getBoundingClientRect(), sky = report.sky;
    const size = canvas.clientWidth, radius = Math.max(1, size / 2 - 24);
    const dx = event.clientX - bounds.left - size / 2, dy = event.clientY - bounds.top - size / 2;
    const elevation = 90 * (1 - Math.hypot(dx, dy) / radius);
    const azimuth = (Math.atan2(dx, -dy) * 180 / Math.PI + 360) % 360;
    const az = Math.floor(azimuth / sky.azStep), el = Math.min(Math.floor(elevation / sky.elStep), 90 / sky.elStep - 1);
    const cell = elevation >= 0 && (sky.devices[device] || []).find(c => c[0] === az && c[1] === el);
    if (!cell) return leave();
    hover = {chart: 'coverage', cell};
    draw();
    tip(event, ['Azimuth ' + az * sky.azStep + '–' + (az + 1) * sky.azStep + '° · elevation ' + el * sky.elStep + '–' + (el + 1) * sky.elStep + '°',
      'Mean ' + cell[2].toFixed(1) + ' dB-Hz · peak ' + cell[4].toFixed(1) + ' dB-Hz', cell[3].toLocaleString() + ' samples']);
  }

  function draw() {
    if (!report || report.error || !report.ranges) return;
    const selected = report.ranges.find(r => r.key === range) || report.ranges[0];
    for (const chart of charts) drawChart(chart, selected);
    drawSky();
  }

  function render(problem) {
    const status = get('history-status'), body = get('history-reports');
    const message = problem || report?.error || (!report && 'Loading history…');
    body.hidden = Boolean(message);
    status.textContent = message || 'Stored in ' + report.store + ' · minute detail kept for ' + report.days + ' days';
    status.className = message ? '' : 'synced';
    if (message) return;
    if (!report.ranges.some(r => r.key === range)) range = report.ranges[0].key;
    get('history-range').replaceChildren(...report.ranges.map(r => {
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = r.label;
      button.setAttribute('aria-pressed', String(r.key === range));
      button.onclick = () => { range = r.key; hover = null; render(); };
      return button;
    }));
    const devices = Object.keys(report.sky.devices).sort(), selector = get('coverage-device');
    if (!devices.includes(device)) device = devices[0] || '';
    selector.replaceChildren(...devices.map(d => new Option(d, d)));
    selector.value = device;
    selector.parentElement.hidden = devices.length < 2;
    get('coverage-days').textContent = report.days;
    draw();
  }

  async function load() {
    if (loading) return;
    loading = true;
    try {
      const response = await fetch('history.json', {cache:'no-store'});
      if (response.status === 404) { report = null; render('History is switched off, or the collector has not written it yet.'); return; }
      if (!response.ok) throw Error();
      report = await response.json();
      render();
    } catch {
      render('History is unavailable.');
    } finally {
      loading = false;
    }
  }

  // Called when the tab opens or closes. History changes once a minute.
  function show(visible) {
    clearInterval(timer); timer = null;
    if (!visible) return;
    load();
    timer = setInterval(load, 60000);
  }

  if (typeof document !== 'undefined') {
    for (const chart of charts) {
      get(chart.id).addEventListener('mousemove', event => overChart(chart, event));
      get(chart.id).addEventListener('mouseleave', leave);
    }
    get('coverage').addEventListener('mousemove', overSky);
    get('coverage').addEventListener('mouseleave', leave);
    get('coverage-device').onchange = event => { device = event.target.value; hover = null; draw(); };
    const scale = get('coverage-scale');
    scale.replaceChildren(...ramp.map(step => { const block = document.createElement('i'); block.style.background = step; return block; }));
  }
  return {show, draw, ticks, scaleFor, color, ramp};
})();
if (typeof module !== 'undefined') module.exports = HistoryView;
