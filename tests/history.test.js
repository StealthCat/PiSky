'use strict';
const assert = require('node:assert');
const test = require('node:test');
global.Markers = require('../web/markers.js');
const HistoryView = require('../web/history.js');

test('axis ticks are round numbers inside the range', () => {
  assert.deepStrictEqual(HistoryView.ticks(-12, 31), [-10, 0, 10, 20, 30]);
  assert.deepStrictEqual(HistoryView.ticks(0.1, 0.9), [0.2, 0.4, 0.6, 0.8]);
});

test('a time axis takes one unit from its largest value', () => {
  assert.deepStrictEqual(HistoryView.scaleFor(4.2e-7, {seconds: true}), {factor: 1e-9, unit: 'ns'});
  assert.deepStrictEqual(HistoryView.scaleFor(0.0031, {seconds: true}), {factor: 1e-3, unit: 'ms'});
  assert.deepStrictEqual(HistoryView.scaleFor(12, {unit: 'ppm'}), {factor: 1, unit: 'ppm'});
});

test('signal strength maps onto the ramp and is clamped at both ends', () => {
  const ramp = HistoryView.ramp;
  assert.strictEqual(HistoryView.color(5), ramp[0]);
  assert.strictEqual(HistoryView.color(15), ramp[0]);
  assert.strictEqual(HistoryView.color(50), ramp[ramp.length - 1]);
  assert.strictEqual(HistoryView.color(70), ramp[ramp.length - 1]);
});

test('durations read in the two largest units', () => {
  assert.strictEqual(HistoryView.span(42), '42 s');
  assert.strictEqual(HistoryView.span(3 * 3600 + 5 * 60), '3 h 5 min');
  assert.strictEqual(HistoryView.span(2 * 86400 + 4 * 3600 + 59), '2 d 4 h');
});

test('position spread is measured from the average of the fixes', () => {
  // Nine fixes at the origin and one 10 m east, on a 0.5 m grid.
  const stats = HistoryView.spread([[0, 0, 9], [20, 0, 1]], 0.5);
  assert.strictEqual(stats.total, 10);
  assert.strictEqual(stats.east, 1);
  assert.strictEqual(stats.half, 1);
  assert.strictEqual(stats.most, 9);
  assert.strictEqual(HistoryView.spread([], 0.5), null);
});

test('the period shown is the one chosen, else 24 hours, else the longest offered', () => {
  const ranges = keys => keys.map(key => ({key}));
  assert.strictEqual(HistoryView.chosen(ranges(['2h', '8h', '24h', '48h']), '8h').key, '8h');
  assert.strictEqual(HistoryView.chosen(ranges(['2h', '8h', '24h', '48h']), '1y').key, '24h');
  assert.strictEqual(HistoryView.chosen(ranges(['2h', '8h']), '24h').key, '8h');
});

test('the satellite table sorts by name or by any of its values', () => {
  // key, system, first seen, last seen, peak, seconds in fix, seconds in view
  const list = [['0:12', 0, 50, 900, 41, 300, 800], ['0:5', 0, 10, 950, 47, 700, 900], ['2:7', 2, 30, 700, 38, 0, 400]];
  const order = (column, descending) => HistoryView.sortSatellites(list, column, descending).map(v => v[0]);
  assert.deepStrictEqual(order(4, true), ['0:5', '0:12', '2:7']);
  assert.deepStrictEqual(order(1, false), ['0:5', '2:7', '0:12']);
  assert.deepStrictEqual(order(3, true), ['0:5', '0:12', '2:7']);
  // Names sort by system, then by number as a number: GPS 5 comes before GPS 12.
  assert.deepStrictEqual(order(0, false), ['2:7', '0:5', '0:12']);
  assert.deepStrictEqual(order(0, true), ['0:12', '0:5', '2:7']);
  assert.strictEqual(list[0][0], '0:12');
});

test('satellites identified by PRN stay with their constellation in natural name order', () => {
  const list = [['0:2', 0], ['P:310', 2], ['P:302', 2], ['2:12', 2]];
  assert.deepStrictEqual(HistoryView.sortSatellites(list, 0, false).map(row => row[0]),
    ['2:12', 'P:302', 'P:310', '0:2']);
});

test('the cursor uses time across sparse series and ignores gaps and out-of-window points', () => {
  const spec = {start: 61, end: 360, step: 60, times: [60, 120, 180, 300, 360],
    series: [{values: [1, 2, null, 3, 4]}]};
  assert.strictEqual(HistoryView.nearestSample(spec, 62), -1);
  assert.strictEqual(HistoryView.nearestSample(spec, 122), 1);
  assert.strictEqual(HistoryView.nearestSample(spec, 180), -1);
  assert.strictEqual(HistoryView.nearestSample(spec, 237), -1);
  assert.strictEqual(HistoryView.nearestSample(spec, 359), 3);
  assert.strictEqual(HistoryView.nearestSample(spec, 360), -1);
  assert.strictEqual(HistoryView.fraction(180, 60, 300), 0.5);
});
