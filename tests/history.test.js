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
