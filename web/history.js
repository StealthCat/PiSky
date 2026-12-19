'use strict';
// The History tab: what the clock, the satellites and the position did over time.
const HistoryView = (() => {
  const get = id => document.getElementById(id);
  const make = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const ink = '#edf6f6', muted = '#abc2ca', grid = '#28444f', blue = '#338ced', surface = '#10232b';
  // One hue, dark for low values and light for high ones.
  const ramp = ['#0e3d7e','#0f4a96','#1757ac','#1b64be','#2370cd','#257de0','#338ced',
    '#519ced','#6aabf1','#84b9f3','#9dc8f7','#b6d5f8','#cce3fd'];
  const weakest = 15, strongest = 50;
  const sourceColors = ['#338ced','#9887ef','#00a888','#e76624','#e24d8b','#d28e05'];
  const fixStates = {'3D': ['3D fix', '#0aac23'], '2D': ['2D fix', '#d28e05'], none: ['No fix', '#eb6263']};
  const notRecorded = ['Not recorded', '#1c343d'];
  const clockCharts = [
    {id:'clock-correction', field:1, seconds:true},
    {id:'clock-rms', field:2, seconds:true},
    {id:'clock-frequency', field:3, unit:'ppm'},
    {id:'clock-skew', field:4, unit:'ppm'}
  ];
  const chartIds = [...clockCharts.map(chart => chart.id), 'sat-count', 'dop-history'];
  const plots = {};
  const fraction = (time, start, end) => (time - start) / (end - start);
  const inWindow = (t, spec) => t >= spec.start && t < spec.end;
  let timelineFrame = null;
  let sorting = {column: 0, descending: false};
  let report = null, range = '24h', device = '', timer = null, hover = null, loading = false;
  let trackLayout = null, scatterLayout = null;

  const finite = Number.isFinite;
  const tidy = value => Number(value.toPrecision(3)).toString();
  const mean = values => values.reduce((a, b) => a + b, 0) / values.length;
  // Picks one unit for a whole axis from the largest value on it.
  function scaleFor(limit, spec) {
    if (!spec.seconds) return {factor:1, unit:spec.unit || ''};
    for (const [factor, unit] of [[1,'s'],[1e-3,'ms'],[1e-6,'µs'],[1e-9,'ns']]) {
      if (limit >= factor) return {factor, unit};
    }
    return {factor:1e-9, unit:'ns'};
  }
  function seconds(value) {
    if (!finite(value)) return '—';
    const scale = scaleFor(Math.abs(value), {seconds:true});
    return tidy(value / scale.factor) + ' ' + scale.unit;
  }
  function span(value) {
    if (!finite(value)) return '—';
    const minutes = Math.floor(value / 60), hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
    if (days) return days + ' d ' + hours % 24 + ' h';
    if (hours) return hours + ' h ' + minutes % 60 + ' min';
    return minutes ? minutes + ' min' : Math.round(value) + ' s';
  }
  function ticks(low, high, count = 5) {
    const rough = (high - low) / count, power = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= rough);
    const out = [];
    for (let v = Math.ceil(low / step) * step; v <= high + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(12)));
    return out;
  }
  function when(time, period) {
    const date = new Date(time * 1000);
    const clock = date.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
    const day = date.toLocaleDateString([], {month:'short', day:'numeric'});
    return period <= 86400 ? clock : period <= 14 * 86400 ? day + ' ' + clock : day;
  }
  const preciseTime = time => new Date(time * 1000).toLocaleString([], {
    month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit'
  });
  const moment = time => when(time, 7 * 86400);
  function satelliteName(key) {
    const [system, number] = key.split(':');
    return system === 'P' ? 'PRN ' + number : Markers.style(Number(system)).name + ' ' + number;
  }
  const systemName = id => Markers.style(id).name;

  function prepare(canvas, height) {
    const width = canvas.clientWidth, ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    const c = canvas.getContext('2d'); c.scale(ratio, ratio);
    c.font = '12px system-ui';
    return {c, width};
  }
  function empty(c, width, height, text) {
    c.fillStyle = muted; c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText(text, width / 2, height / 2); c.textBaseline = 'alphabetic';
  }

  // A time chart. spec: {times, series:[{label,color,values,area}], start, end, period, step, seconds|unit, floor}.
  // Series marked area are stacked from zero; the others are lines. A null value breaks a line.
  function plot(id, spec) {
    const canvas = get(id), height = 190, {c, width} = prepare(canvas, height);
    const box = {left:0, right:width, top:12, bottom:height - 26};
    const {times, series} = spec, areas = series.filter(s => s.area), lines = series.filter(s => !s.area);
    const stacked = times.map((_, i) => areas.some(s => finite(s.values[i]))
      ? areas.reduce((sum, s) => sum + (s.values[i] || 0), 0) : null);
    const all = [...lines.flatMap(s => s.values), ...stacked].filter(finite);
    plots[id] = null;
    if (!all.length) { empty(c, width, height, 'No measurements in this period yet'); return null; }
    let low = Math.min(...all), high = Math.max(...all);
    if (spec.floor !== undefined) low = Math.min(low, spec.floor);
    if (low === high) { const pad = Math.abs(low) * 0.1 || 1e-9; low -= spec.floor === undefined ? pad : 0; high += pad; }
    const pad = (high - low) * 0.08; high += pad; if (spec.floor === undefined) low -= pad;
    const scale = scaleFor(Math.max(Math.abs(low), Math.abs(high)), spec);
    const label = value => tidy(value) + (scale.unit ? ' ' + scale.unit : '');
    const marks = ticks(low / scale.factor, high / scale.factor);
    const x = t => box.left + fraction(t, spec.start, spec.end) * (box.right - box.left);
    const y = v => box.bottom - (v - low) / (high - low) * (box.bottom - box.top);
    c.lineWidth = 1; c.textBaseline = 'middle';
    for (const tick of marks) {
      const py = y(tick * scale.factor);
      c.strokeStyle = tick === 0 ? '#41616c' : grid; c.beginPath(); c.moveTo(box.left, py); c.lineTo(box.right, py); c.stroke();
    }
    c.textBaseline = 'alphabetic'; c.fillStyle = muted;
    const parts = width < 560 ? 2 : 4;
    for (let i = 0; i <= parts; i++) {
      const t = spec.start + (spec.end - spec.start) * i / parts;
      c.textAlign = i === 0 ? 'left' : i === parts ? 'right' : 'center';
      c.fillText(when(t, spec.period), x(t), height - 7);
    }
    c.save();
    c.beginPath();
    c.rect(box.left, box.top, box.right - box.left, box.bottom - box.top);
    c.clip();
    const joined = (i, values) => i > 0 && finite(values[i - 1]) && times[i] - times[i - 1] <= spec.step * 1.5;
    // Stacked areas, one run of unbroken samples at a time.
    const base = times.map(() => 0);
    for (const layer of areas) {
      const top = base.map((b, i) => stacked[i] === null ? null : b + (layer.values[i] || 0));
      c.fillStyle = layer.color;
      for (let i = 0; i < times.length; i++) {
        if (top[i] === null) continue;
        let end = i;
        while (end + 1 < times.length && top[end + 1] !== null && times[end + 1] - times[end] <= spec.step * 1.5) end++;
        const until = x(Math.min(spec.end, times[end] + spec.step));
        c.beginPath();
        if (end === i) c.rect(x(times[i]), y(top[i]), until - x(times[i]), y(base[i]) - y(top[i]));
        else {
          c.moveTo(x(times[i]), y(base[i]));
          for (let k = i; k <= end; k++) c.lineTo(x(times[k]), y(top[k]));
          c.lineTo(until, y(top[end]));
          c.lineTo(until, y(base[end]));
          for (let k = end; k >= i; k--) c.lineTo(x(times[k]), y(base[k]));
          c.closePath();
        }
        c.fill();
        i = end;
      }
      top.forEach((value, i) => { if (value !== null) base[i] = value; });
    }
    for (const line of lines) {
      c.strokeStyle = line.color; c.lineWidth = line.thin ? 1.5 : 2; c.lineJoin = c.lineCap = 'round'; c.beginPath();
      line.values.forEach((value, i) => {
        if (!finite(value)) return;
        const px = x(times[i]), py = y(value);
        if (joined(i, line.values)) c.lineTo(px, py); else c.moveTo(px, py);
        // A timestamp marks the start of an average. Show its whole interval,
        // including isolated readings, without extending it through a gap.
        if (!joined(i + 1, line.values) || !finite(line.values[i + 1])) {
          c.lineTo(x(Math.min(spec.end, times[i] + spec.step)), py);
        }
      });
      c.stroke();
    }
    // Keep the time axis edge to edge. Move the scale out of the way
    // when the cursor is inspecting the first few samples.
    c.save();
    const right = hover && inWindow(hover.time, spec) && x(hover.time) < 88;
    c.textAlign = right ? 'right' : 'left';
    c.textBaseline = 'middle';
    c.lineJoin = 'round';
    c.strokeStyle = surface;
    c.lineWidth = 4;
    c.fillStyle = ink;
    for (const tick of marks) {
      const text = label(tick), px = right ? width - 4 : 4;
      const py = Math.max(box.top + 8, y(tick * scale.factor) - 9);
      c.strokeText(text, px, py);
      c.fillText(text, px, py);
    }
    c.restore();
    c.lineWidth = 1; c.lineCap = 'butt';
    if (hover && inWindow(hover.time, spec)) {
      const px = x(hover.time), index = times.indexOf(hover.time);
      c.strokeStyle = '#7d98a1'; c.beginPath(); c.moveTo(px, box.top); c.lineTo(px, box.bottom); c.stroke();
      for (const line of lines) {
        if (!finite(line.values[index])) continue;
        c.fillStyle = line.color; c.strokeStyle = surface; c.lineWidth = 2;
        c.beginPath(); c.arc(px, y(line.values[index]), 4.5, 0, 2 * Math.PI); c.fill(); c.stroke(); c.lineWidth = 1;
      }
    }
    c.restore();
    plots[id] = {spec, x, label: value => label(Number(value) / scale.factor)};
    return plots[id];
  }
  function legend(id, entries) {
    get(id).replaceChildren(...entries.map(({label, color, line}) => {
      const item = make('span'), swatch = make('i', undefined, line ? 'line' : '');
      swatch.style.background = color; item.append(swatch, label);
      return item;
    }));
  }

  function drawClock(selected) {
    const end = report.generated, start = end - selected.seconds;
    for (const chart of clockCharts) {
      const values = selected.points.map(p => p[chart.field]);
      const made = plot(chart.id, {times: selected.points.map(p => p[0]), series: [{color: blue, values}],
        start, end, period: selected.seconds, step: selected.step, seconds: chart.seconds, unit: chart.unit});
      const known = values.filter(finite);
      get(chart.id + '-summary').textContent = made
        ? 'Lowest ' + made.label(Math.min(...known)) + ' · mean ' + made.label(mean(known)) + ' · highest ' + made.label(Math.max(...known)) : '';
    }
  }

  function drawSatellites(selected) {
    const detail = selected.detail, end = report.generated, start = end - selected.seconds;
    const data = detail.gps[device] || {};
    const times = Array.from({length: Math.max(data.seen?.length || 0, data.pdop?.length || 0, data.hdop?.length || 0)},
      (_, i) => detail.start + i * detail.step);
    const frame = {times, start, end, period: selected.seconds, step: detail.step};
    const systems = Object.keys(data).filter(name => name.startsWith('used.')).map(name => Number(name.slice(5))).sort((a, b) => a - b);
    const layers = systems.map(id => ({label: systemName(id) + ' used', color: Markers.style(id).color, values: data['used.' + id], area: true}));
    const view = {label: 'In view', color: ink, values: data.seen || [], thin: true};
    plot('sat-count', {...frame, series: [...layers, view], floor: 0});
    legend('sat-count-legend', [...layers.map(l => ({label: l.label, color: l.color})), {label: 'All in view', color: ink, line: true}]);
    const dop = [{label: 'Position DOP', color: blue, values: data.pdop || []}, {label: 'Horizontal DOP', color: '#e76624', values: data.hdop || []}];
    plot('dop-history', {...frame, series: dop, floor: 0});
    legend('dop-history-legend', dop.map(s => ({...s, line: true})));
  }

  function sparkline(values, start, end, firstTime, step) {
    const canvas = make('canvas', undefined, 'spark');
    requestAnimationFrame(() => {
      const known = values.filter(finite);
      if (!canvas.clientWidth || !known.length) return;
      const {c, width} = prepare(canvas, 28);
      const low = Math.min(...known), high = Math.max(...known), spread = high - low || 1;
      c.strokeStyle = blue; c.lineWidth = 1.5; c.lineJoin = c.lineCap = 'round'; c.beginPath();
      values.forEach((value, i) => {
        if (!finite(value)) return;
        const px = 2 + fraction(firstTime + i * step, start, end) * (width - 4), py = 25 - (value - low) / spread * 22;
        if (i && finite(values[i - 1])) c.lineTo(px, py); else { c.moveTo(px, py); c.lineTo(px + 0.01, py); }
      });
      c.stroke();
    });
    return canvas;
  }
  function drawSources(selected) {
    const detail = selected.detail;
    const first = Math.max(0, Math.ceil((report.generated - selected.seconds - detail.start) / detail.step));
    const rows = Object.entries(detail.sources).map(([key, source]) => {
      const pick = name => (source[name] || []).slice(first), known = name => pick(name).filter(finite);
      const offsets = known('offset'), errors = known('error'), reach = known('reach');
      const row = make('tr');
      const cells = [source.label || key,
        offsets.length ? seconds(mean(offsets)) : '—',
        offsets.length ? seconds(Math.min(...offsets)) + ' to ' + seconds(Math.max(...offsets)) : '—',
        errors.length ? seconds(mean(errors)) : '—',
        reach.length ? Math.round(mean(reach) * 100) + '%' : '—'];
      row.append(...cells.map(text => make('td', text)));
      const trend = make('td'); trend.append(sparkline(pick('offset'),
        report.generated - selected.seconds, report.generated, detail.start + first * detail.step, detail.step)); row.append(trend);
      return [reach.length || offsets.length ? row : null, errors.length ? mean(errors) : Infinity];
    }).filter(([row]) => row).sort((a, b) => a[1] - b[1]).map(([row]) => row);
    get('source-history').replaceChildren(...rows);
    get('source-history-empty').hidden = rows.length > 0;
  }

  function drawTimeline(selected) {
    const timeline = report.timeline, end = report.generated;
    const period = Math.min(selected.seconds, timeline.seconds), start = end - period;
    timelineFrame = {start, end};
    const tracks = timeline.tracks.filter(track => track.key === 'clock' || track.key === 'fix ' + device);
    const sources = [];
    const look = (track, value) => {
      if (value === 'gap') return notRecorded;
      if (track.key !== 'clock') return fixStates[value] || fixStates.none;
      if (!value) return ['Not synchronized', '#eb6263'];
      if (!sources.includes(value)) sources.push(value);
      return [value, sourceColors[sources.indexOf(value) % sourceColors.length]];
    };
    get('timeline').replaceChildren(...tracks.map(track => {
      const strip = make('div', undefined, 'strip'), totals = new Map();
      track.segments.forEach(([from, value], i) => {
        const until = i + 1 < track.segments.length ? track.segments[i + 1][0] : end;
        const left = Math.max(from, start), length = until - left;
        if (length <= 0) return;
        const [label, color] = look(track, value), piece = make('i');
        piece.style.cssText = 'left:' + (left - start) / period * 100 + '%;width:' + length / period * 100 + '%;background:' + color;
        piece.onmousemove = event => {
          const bounds = strip.getBoundingClientRect();
          cursor(start + period * (event.clientX - bounds.left) / bounds.width);
          tip(event, [label, preciseTime(left) + ' to ' + preciseTime(until), span(length)]);
        };
        piece.onmouseleave = leave;
        strip.append(piece);
        const total = totals.get(label) || {color, time: 0};
        total.time += length; totals.set(label, total);
      });
      const recorded = [...totals].filter(([label]) => label !== notRecorded[0]).reduce((sum, [, total]) => sum + total.time, 0);
      const shares = make('div', undefined, 'legend');
      for (const [label, total] of [...totals].sort((a, b) => b[1].time - a[1].time)) {
        const item = make('span'), swatch = make('i'); swatch.style.background = total.color;
        const part = total.time / recorded * 100;
        const share = label === notRecorded[0] ? span(total.time) : part.toFixed(part > 99.5 && part < 100 || part < 0.1 ? 2 : 1) + '%';
        item.append(swatch, label + ' ' + share); shares.append(item);
      }
      const row = make('div', undefined, 'track');
      row.append(make('h3', track.key === 'clock' ? 'Clock source' : 'Position fix'), strip, shares);
      return row;
    }));
    const axis = make('div', undefined, 'axis');
    axis.append(make('span', when(start, period)), make('span', when(start + period / 2, period)), make('span', when(end, period)));
    get('timeline').append(tracks.length ? axis : make('p', 'Nothing recorded yet.'));
    get('timeline-note').textContent = period < selected.seconds ? ' The timeline is kept for ' + report.days + ' days.' : '';
  }

  function color(strength) {
    const share = Math.min(1, Math.max(0, (strength - weakest) / (strongest - weakest)));
    return ramp[Math.round(share * (ramp.length - 1))];
  }
  // Shared by the two sky plots: north up, east right, horizon at the rim.
  function dome(id) {
    const canvas = get(id), size = canvas.clientWidth, {c} = prepare(canvas, size);
    const cx = size / 2, cy = size / 2, radius = Math.max(1, size / 2 - 24);
    const ring = elevation => radius * (1 - elevation / 90);
    const turn = azimuth => (azimuth - 90) * Math.PI / 180;
    const place = (az, el) => [cx + ring(el) * Math.cos(turn(az)), cy + ring(el) * Math.sin(turn(az))];
    const frame = () => {
      c.lineWidth = 1;
      for (const elevation of [0, 30, 60]) {
        c.strokeStyle = elevation ? '#38555f' : '#73988f'; c.beginPath(); c.arc(cx, cy, ring(elevation), 0, 2 * Math.PI); c.stroke();
      }
      c.fillStyle = '#b1c8cf'; c.textAlign = 'center'; c.textBaseline = 'middle';
      for (const [label, az] of [['N',0],['E',90],['S',180],['W',270]]) {
        c.fillText(label, cx + (radius + 12) * Math.cos(turn(az)), cy + (radius + 12) * Math.sin(turn(az)));
      }
      c.textBaseline = 'alphabetic';
    };
    return {c, size, cx, cy, radius, ring, turn, place, frame};
  }

  function drawSky() {
    const {c, size, cx, cy, ring, turn, frame} = dome('coverage');
    const sky = report.sky, cells = sky.devices[device] || [];
    const outline = (az, el) => {
      c.beginPath();
      c.arc(cx, cy, ring(el * sky.elStep), turn(az * sky.azStep), turn((az + 1) * sky.azStep));
      c.arc(cx, cy, ring((el + 1) * sky.elStep), turn((az + 1) * sky.azStep), turn(az * sky.azStep), true);
      c.closePath();
    };
    for (const [az, el, strength] of cells) {
      outline(az, el); c.fillStyle = color(strength); c.fill();
      c.strokeStyle = surface; c.lineWidth = 1; c.stroke();
    }
    frame();
    if (!cells.length) empty(c, size, size, 'No signal reports stored yet');
    if (hover && hover.chart === 'coverage') {
      outline(hover.cell[0], hover.cell[1]); c.strokeStyle = ink; c.lineWidth = 2; c.stroke(); c.lineWidth = 1;
    }
    const samples = cells.reduce((sum, cell) => sum + cell[3], 0);
    get('coverage-summary').textContent = cells.length
      ? cells.length + ' of ' + (360 / sky.azStep) * (90 / sky.elStep) + ' sky cells have signal reports · ' + samples.toLocaleString() + ' samples'
      : '';
  }

  function drawTracks() {
    const {c, size, place, frame} = dome('tracks');
    const tracks = report.tracks.devices[device] || {}, gap = report.tracks.step * 3.5;
    frame();
    const points = [], systems = new Set();
    for (const [key, path] of Object.entries(tracks)) {
      const system = key.startsWith('P:') ? Markers.fromPRN(Number(key.slice(2))) : Number(key.split(':')[0]);
      systems.add(Markers.systems[system] ? system : 99);
      const tint = Markers.style(system).color;
      path.forEach(([t, az, el, used], i) => {
        const [px, py] = place(az, el);
        points.push({key, t, az, el, used, px, py});
        if (!i || t - path[i - 1][0] > gap) return;
        const [qx, qy] = place(path[i - 1][1], path[i - 1][2]);
        // Thick while the satellite was in the fix, thin while it was only in view.
        const fixed = used && path[i - 1][3];
        c.strokeStyle = tint; c.lineWidth = fixed ? 3 : 1; c.globalAlpha = fixed ? 1 : 0.75;
        c.beginPath(); c.moveTo(qx, qy); c.lineTo(px, py); c.stroke();
      });
      const [t, az, el, used] = path[path.length - 1];
      c.globalAlpha = 1;
      if (report.generated - t <= gap) { const [px, py] = place(az, el); Markers.draw(c, px, py, 4.6, system, Boolean(used)); }
    }
    c.globalAlpha = 1; c.lineWidth = 1;
    if (!points.length) empty(c, size, size, 'No satellite paths stored yet');
    if (hover && hover.chart === 'tracks') {
      c.strokeStyle = ink; c.lineWidth = 2; c.beginPath(); c.arc(hover.point.px, hover.point.py, 6, 0, 2 * Math.PI); c.stroke(); c.lineWidth = 1;
    }
    trackLayout = points;
    get('tracks-legend').replaceChildren(...[...systems].sort((a, b) => a - b).map(id => {
      const item = make('span'); item.append(Markers.icon(id, true), systemName(id)); return item;
    }));
  }
  // Satellites ordered by a table column: 0 is the name, 1 to 5 the values after it.
  function sortSatellites(list, column, descending) {
    const order = column === 0
      ? (a, b) => systemName(a[1]).localeCompare(systemName(b[1])) ||
          satelliteName(a[0]).localeCompare(satelliteName(b[0]), undefined, {numeric: true})
      : (a, b) => a[column + 1] - b[column + 1];
    return list.slice().sort((a, b) => (descending ? -1 : 1) * order(a, b));
  }
  function listSatellites() {
    [...get('satellite-columns').cells].forEach((cell, column) => {
      const button = cell.firstChild.nodeType === 1 ? cell.firstChild : make('button', cell.textContent);
      if (button !== cell.firstChild) {
        button.type = 'button';
        // A new column starts with names from A and with the largest values first.
        button.onclick = () => { sorting = {column, descending: sorting.column === column ? !sorting.descending : column > 0}; listSatellites(); };
        cell.replaceChildren(button);
      }
      const arrow = sorting.column === column ? (sorting.descending ? ' ↓' : ' ↑') : '';
      button.textContent = button.textContent.replace(/ [↓↑]$/, '') + arrow;
      if (arrow) cell.setAttribute('aria-sort', sorting.descending ? 'descending' : 'ascending');
      else cell.removeAttribute('aria-sort');
    });
    const rows = sortSatellites(report.satellites[device] || [], sorting.column, sorting.descending).map(([key, system, first, last, peak, used, seen]) => {
      const row = make('tr'), name = make('td', satelliteName(key));
      name.prepend(Markers.icon(system, used > 0));
      row.append(name, ...[moment(first), moment(last), peak ? peak.toFixed(1) + ' dB-Hz' : '—', span(used), span(seen)].map(text => make('td', text)));
      return row;
    });
    get('satellite-history').replaceChildren(...rows);
    get('satellite-count').textContent = rows.length;
  }

  // Half and 95% of fixes lie within these distances of the average position.
  function spread(cells, size) {
    const total = cells.reduce((sum, cell) => sum + cell[2], 0);
    if (!total) return null;
    const east = cells.reduce((sum, [x, , n]) => sum + x * n, 0) / total * size;
    const north = cells.reduce((sum, [, y, n]) => sum + y * n, 0) / total * size;
    const ranked = cells.map(([x, y, n]) => [Math.hypot(x * size - east, y * size - north), n]).sort((a, b) => a[0] - b[0]);
    const within = share => { let count = 0; for (const [distance, n] of ranked) { count += n; if (count >= share * total) return distance; } return 0; };
    return {total, east, north, half: within(0.5), most: within(0.95)};
  }
  function drawScatter() {
    const canvas = get('scatter'), size = canvas.clientWidth, {c} = prepare(canvas, size);
    const cells = report.scatter.devices[device] || [], cell = report.scatter.cell, stats = spread(cells, cell);
    scatterLayout = null;
    if (!stats) { empty(c, size, size, 'No position fixes stored yet'); get('scatter-summary').textContent = ''; return; }
    if (size < 80) return;
    const reach = Math.max(2, stats.most * 1.5), scale = (size / 2 - 22) / reach, cx = size / 2, cy = size / 2;
    const px = east => cx + (east - stats.east) * scale, py = north => cy - (north - stats.north) * scale;
    const step = [0.5, 1, 2, 5, 10, 20, 50, 100, 200].find(s => reach / s <= 4) || 500;
    const most = Math.log1p(Math.max(...cells.map(v => v[2]))), side = Math.max(2, cell * scale), inset = side > 5 ? 1 : 0;
    for (const [x, y, n] of cells) {
      c.fillStyle = ramp[Math.round(Math.log1p(n) / most * (ramp.length - 1))];
      c.fillRect(px(x * cell) - side / 2, py(y * cell) - side / 2, side - inset, side - inset);
    }
    c.lineWidth = 1; c.textAlign = 'center';
    for (let metres = step; metres <= reach; metres += step) {
      c.strokeStyle = '#41616c'; c.beginPath(); c.arc(cx, cy, metres * scale, 0, 2 * Math.PI); c.stroke();
      c.fillStyle = muted; c.fillText(metres + ' m', cx, cy + metres * scale - 4);
    }
    c.strokeStyle = ink; c.fillStyle = ink; c.textAlign = 'left';
    for (const [distance, label, dash] of [[stats.half, '50%', []], [stats.most, '95%', [5, 4]]]) {
      const radius = Math.max(2, distance * scale), at = radius * Math.SQRT1_2;
      c.setLineDash(dash); c.lineWidth = 1.5; c.beginPath(); c.arc(cx, cy, radius, 0, 2 * Math.PI); c.stroke();
      c.fillText(label, cx + at + 5, cy - at - 3);
    }
    c.setLineDash([]); c.lineWidth = 1;
    c.fillStyle = '#b1c8cf'; c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText('N', cx, 10); c.fillText('S', cx, size - 9); c.fillText('E', size - 9, cy); c.fillText('W', 9, cy);
    c.textBaseline = 'alphabetic';
    if (hover && hover.chart === 'scatter') {
      c.strokeStyle = ink; c.lineWidth = 2;
      c.strokeRect(px(hover.cell[0] * cell) - side / 2 - 1, py(hover.cell[1] * cell) - side / 2 - 1, side + 2, side + 2); c.lineWidth = 1;
    }
    scatterLayout = {cells, cell, stats, scale, cx, cy};
    get('scatter-summary').textContent = stats.total.toLocaleString() + ' fixes · half within ' + tidy(Math.max(stats.half, cell / 2)) +
      ' m and 95% within ' + tidy(Math.max(stats.most, cell / 2)) + ' m of the average position';
  }

  // False only when the collector says Chrony was not installed when it started.
  const clocked = () => report.chrony !== false;
  function drawRecords() {
    const same = text => text;
    const tiles = [
      ['used', 'Most satellites used', v => String(Math.round(v)), same],
      ['pdop', 'Best position DOP', v => v.toFixed(2), same],
      ['signal', 'Strongest signal', v => v.toFixed(1) + ' dB-Hz', satelliteName],
      ['fix', 'Longest 3D fix', span, same],
      ['sync', 'Longest synchronized', span, same]
    ];
    get('records').replaceChildren(...tiles.filter(([key]) => key !== 'sync' || clocked()).map(([key, title, show, describe]) => {
      const tile = make('article'), record = report.records[key];
      tile.append(make('small', title), make('strong', record ? show(record[0]) : '—'),
        make('small', record ? describe(record[2]) + ' · ' + moment(record[1]) : 'Nothing recorded yet'));
      return tile;
    }));
  }

  function tip(event, lines) {
    const box = get('history-tip');
    box.replaceChildren(...lines.map((line, i) => make(i ? 'span' : 'strong', line)));
    box.hidden = false;
    const panel = get('history').getBoundingClientRect();
    const left = Math.min(event.clientX - panel.left + 14, panel.width - box.offsetWidth - 4);
    box.style.left = Math.max(0, left) + 'px';
    box.style.top = (event.clientY - panel.top + 16) + 'px';
  }
  function cursor(time) {
    hover = finite(time) ? {time} : null;
    const active = hover && timelineFrame && inWindow(time, timelineFrame);
    const timeline = get('timeline');
    timeline.classList.toggle('with-cursor', Boolean(active));
    if (active) timeline.style.setProperty('--cursor', fraction(time, timelineFrame.start, timelineFrame.end) * 100 + '%');
    for (const id of chartIds) if (plots[id]) plot(id, plots[id].spec);
  }
  function leave() {
    get('history-tip').hidden = true;
    if (finite(hover?.time)) cursor(null);
    else { hover = null; draw(); }
  }
  const pointer = (id, event) => {
    const bounds = get(id).getBoundingClientRect();
    return [event.clientX - bounds.left, event.clientY - bounds.top];
  };

  function nearestSample(spec, time) {
    let index = -1;
    spec.times.forEach((t, i) => {
      // The last point in a run is drawn through the end of its bucket.
      if (!inWindow(t, spec) || time < t - spec.step / 2 || time >= t + spec.step) return;
      if (!spec.series.some(s => finite(s.values[i]))) return;
      if (index < 0 || Math.abs(t - time) < Math.abs(spec.times[index] - time)) index = i;
    });
    return index;
  }

  function overPlot(id, event) {
    const made = plots[id];
    if (!made) return;
    const {spec, x} = made, [px] = pointer(id, event);
    if (px < x(spec.start) || px > x(spec.end)) return leave();
    const time = spec.start + spec.period * (px - x(spec.start)) / (x(spec.end) - x(spec.start));
    const index = nearestSample(spec, time);
    if (index < 0) {
      get('history-tip').hidden = true;
      cursor(time);
      return;
    }
    cursor(spec.times[index]);
    const lines = spec.series.filter(s => finite(s.values[index])).map(s => (s.label ? s.label + ' ' : '') + plots[id].label(s.values[index]));
    tip(event, [when(spec.times[index], Math.max(spec.period, 2 * 86400)), ...lines]);
  }
  function overSky(event) {
    const canvas = get('coverage'), sky = report.sky, [px, py] = pointer('coverage', event);
    const size = canvas.clientWidth, radius = Math.max(1, size / 2 - 24), dx = px - size / 2, dy = py - size / 2;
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
  function overTracks(event) {
    const [px, py] = pointer('tracks', event);
    let best = null, nearest = 12;
    for (const point of trackLayout || []) {
      const distance = Math.hypot(point.px - px, point.py - py);
      if (distance < nearest) { nearest = distance; best = point; }
    }
    if (!best) return leave();
    hover = {chart: 'tracks', point: best};
    draw();
    tip(event, [satelliteName(best.key), moment(best.t) + ' · ' + (best.used ? 'used in the fix' : 'in view'),
      'Azimuth ' + Math.round(best.az) + '° · elevation ' + Math.round(best.el) + '°']);
  }
  function overScatter(event) {
    if (!scatterLayout) return;
    const {cells, cell, stats, scale, cx, cy} = scatterLayout, [px, py] = pointer('scatter', event);
    const x = Math.round(((px - cx) / scale + stats.east) / cell), y = Math.round(((cy - py) / scale + stats.north) / cell);
    const found = cells.find(c => c[0] === x && c[1] === y);
    if (!found) return leave();
    hover = {chart: 'scatter', cell: found};
    draw();
    const east = x * cell - stats.east, north = y * cell - stats.north;
    tip(event, [found[2].toLocaleString() + (found[2] === 1 ? ' fix' : ' fixes'),
      Math.abs(east).toFixed(1) + ' m ' + (east < 0 ? 'west' : 'east') + ' · ' + Math.abs(north).toFixed(1) + ' m ' + (north < 0 ? 'south' : 'north') + ' of average']);
  }

  // Everything drawn on a canvas, redrawn on hover and resize.
  function draw() {
    if (!report || report.error || !report.ranges || get('history-reports').hidden) return;
    const selected = chosen(report.ranges, range);
    if (clocked()) drawClock(selected);
    drawSatellites(selected);
    drawSky();
    drawTracks();
    drawScatter();
  }

  // The period to show: the one chosen, else 24 hours, else the longest there is.
  function chosen(ranges, key) {
    return ranges.find(r => r.key === key) || ranges.find(r => r.key === '24h') || ranges[ranges.length - 1];
  }

  function render(problem) {
    const status = get('history-status'), body = get('history-reports');
    const message = problem || report?.error || (!report && 'Loading history…');
    body.hidden = Boolean(message);
    get('history-controls').hidden = Boolean(message);
    status.textContent = message || '';
    if (message) return;
    const selected = chosen(report.ranges, range);
    get('history-range').replaceChildren(...report.ranges.map(r => {
      const button = make('button', r.label);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(r === selected));
      button.onclick = () => { range = r.key; hover = null; render(); };
      return button;
    }));
    const devices = [...new Set([report.sky.devices, report.satellites, report.scatter.devices, report.tracks.devices,
      ...report.ranges.map(r => r.detail.gps)].flatMap(Object.keys))].sort(), selector = get('history-device');
    if (!devices.includes(device)) device = devices[0] || '';
    selector.replaceChildren(...devices.map(d => new Option(d, d)));
    selector.value = device;
    selector.parentElement.hidden = devices.length < 2;
    for (const node of document.querySelectorAll('.history-days')) node.textContent = report.days;
    get('history-tip').hidden = true;
    get('timeline').classList.remove('with-cursor');
    // The clock's charts, sources and record belong to Chrony, which the collector looks for at its start.
    for (const node of document.querySelectorAll('#history .needs-chrony')) node.hidden = !clocked();
    get('timeline-title').textContent = clocked() ? 'Fix and clock timeline' : 'Fix timeline';
    get('timeline-about').textContent = clocked()
      ? 'When the position fix and the selected time source changed.' : 'When the position fix changed.';
    drawRecords();
    drawTimeline(selected);
    if (clocked()) drawSources(selected);
    listSatellites();
    draw();
  }

  async function load() {
    if (loading) return;
    loading = true;
    let problem;
    try {
      const response = await fetch('history.json', {cache:'no-store'});
      if (response.status === 404) problem = 'History is switched off, or the collector has not written it yet.';
      else if (!response.ok) throw Error();
      else report = await response.json();
    } catch {
      problem = 'History is unavailable.';
    } finally {
      loading = false;
    }
    hover = null;
    render(problem);
  }

  // Called when the tab opens or closes. History changes once a minute.
  function show(visible) {
    clearInterval(timer); timer = null;
    if (!visible) return;
    load();
    timer = setInterval(load, 60000);
  }

  if (typeof document !== 'undefined') {
    const watch = (id, over) => { get(id).addEventListener('mousemove', over); get(id).addEventListener('mouseleave', leave); };
    for (const id of chartIds) watch(id, event => overPlot(id, event));
    watch('coverage', overSky); watch('tracks', overTracks); watch('scatter', overScatter);
    get('history-device').onchange = event => { device = event.target.value; hover = null; render(); };
    get('coverage-scale').replaceChildren(...ramp.map(step => { const block = make('i'); block.style.background = step; return block; }));
  }
  return {show, draw, ticks, scaleFor, color, ramp, span, spread, chosen, sortSatellites, fraction, nearestSample};
})();
if (typeof module !== 'undefined') module.exports = HistoryView;
