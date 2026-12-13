'use strict';
const Chrony = (() => {
  const get = id => document.getElementById(id);
  const states = {'*':'Selected', '+':'Combined', '-':'Excluded', '?':'Unusable',
    x:'Falseticker', '~':'Variable'};
  const types = {'#':'Reference clock', '^':'Server', '=':'Peer'};

  function duration(seconds) {
    if (!Number.isFinite(seconds)) return '—';
    if (!seconds) return '0 s';
    const units = [[86400,'d'],[3600,'h'],[60,'min'],[1,'s'],[1e-3,'ms'],[1e-6,'µs'],[1e-9,'ns']];
    const [scale, unit] = units.find(([scale]) => Math.abs(seconds) >= scale) || units.at(-1);
    return Number((seconds/scale).toPrecision(4))+' '+unit;
  }

  function sourceRow(source) {
    const row = document.createElement('tr');
    if (source.state === '*') row.className = 'selected';
    const state = source.noselect && source.state === '?' ? 'Unselectable'
      : states[source.state] || source.state;
    const values = [source.name, state, types[source.mode] || source.mode,
      source.stratum, duration(2**source.poll), source.reach.toString(8).padStart(3,'0'),
      duration(source.age), duration(source.adjusted), duration(source.measured), duration(source.error)];
    for (const value of values) row.insertCell().textContent = value;
    const history = document.createElement('span');
    history.className = 'reach';
    const results = [];
    for (let bit = 7; bit >= 0; bit--) {
      const block = document.createElement('i');
      const received = source.reach & (1 << bit);
      if (received) block.className = 'hit';
      results.push(received ? 'Received' : 'Missed');
      history.append(block);
    }
    history.title = results.join(' · ');
    row.cells[5].append(history);
    return row;
  }

  // Smallest error first. Sources without a measurement go last, in Chrony's order.
  function byError(sources) {
    const rank = source => Number.isFinite(source.error) ? Math.abs(source.error) : Infinity;
    return [...sources].sort((a, b) => rank(a) === rank(b) ? 0 : rank(a) - rank(b));
  }

  function render(report, error) {
    const status = get('clock-status');
    const problem = error || report?.error || (!report && 'Waiting for a Chrony report');
    get('clock-reports').hidden = Boolean(problem);
    status.className = '';
    if (problem) {
      status.textContent = problem;
      return;
    }
    const selected = report.sources.find(source => source.state === '*');
    const synced = report.stratum > 0 && report.stratum < 16 &&
      ['Normal','Insert second','Delete second'].includes(report.leap);
    status.textContent = synced ? 'Synchronized' : 'Unsynchronized';
    if (synced) status.className = 'synced';
    get('primary').textContent = selected?.name || 'None';
    get('stratum').textContent = report.stratum;
    get('correction').textContent = duration(report.correction);
    get('rms').textContent = duration(report.rms);
    syncRows(get('source-rows'), byError(report.sources).map(sourceRow));
    get('empty-sources').hidden = report.sources.length > 0;
    const reference = report.referenceTime > 0
      ? new Date(report.referenceTime*1000).toISOString().replace('T',' ').replace('Z',' UTC') : '—';
    const details = [
      ['Reference ID',report.reference], ['Reference time',reference],
      ['Leap status',report.leap], ['Last offset',duration(report.last)],
      ['Root delay',duration(report.delay)], ['Root dispersion',duration(report.dispersion)],
      ['Frequency',report.frequency+' ppm'], ['Residual frequency',report.residual+' ppm'],
      ['Skew',report.skew+' ppm'], ['Update interval',duration(report.interval)]
    ];
    get('tracking').replaceChildren(...details.map(([key,value]) => {
      const pair = document.createElement('div');
      const label = document.createElement('dt');
      const field = document.createElement('dd');
      label.textContent = key;
      field.textContent = value;
      pair.append(label,field);
      return pair;
    }));
  }
  return {render, byError};
})();
if (typeof module !== 'undefined') module.exports = Chrony;
