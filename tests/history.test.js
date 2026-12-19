'use strict';
const assert = require('node:assert');
const test = require('node:test');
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

test('the long period is hidden until it holds more than the detailed one', () => {
  const day = 86400, now = 400 * day + 3600;
  const report = (points, gps = {}, sources = {}) => ({generated: now, days: 7, ranges: [
    {key: 'day'}, {key: 'days'},
    {key: 'long', step: day, points, detail: {start: 35 * day, step: day, gps, sources}}]});
  const keys = value => HistoryView.periods(value).map(r => r.key);
  assert.deepStrictEqual(keys(report([])), ['day', 'days']);
  // A day that the 7-day view still covers in part is not more data.
  assert.deepStrictEqual(keys(report([[393 * day, 0, 0, 0, 0]])), ['day', 'days']);
  assert.deepStrictEqual(keys(report([[392 * day, 0, 0, 0, 0]])), ['day', 'days', 'long']);
  // Without Chrony, satellite counts alone can fill the long period.
  const counts = Array(366).fill(null);
  counts[365] = 9;
  assert.deepStrictEqual(keys(report([], {gps0: {used: counts}})), ['day', 'days']);
  counts[300] = 9;
  assert.deepStrictEqual(keys(report([], {gps0: {used: counts}})), ['day', 'days', 'long']);
  assert.deepStrictEqual(keys(report([], {}, {PPS: {label: 'PPS', offset: counts}})), ['day', 'days', 'long']);
});
