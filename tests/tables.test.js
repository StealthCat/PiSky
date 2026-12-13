'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {syncRows} = require('../web/tables.js');

// The few DOM members that syncRows uses.
const cell = text => ({
  childNodes: [text],
  get innerHTML() { return this.childNodes.join(''); },
  replaceChildren(...nodes) { this.childNodes = nodes; }
});
const row = (texts, className = '') => ({className, cells: texts.map(cell)});
function body() {
  const rows = [];
  const own = item => Object.assign(item, {
    remove() { rows.splice(rows.indexOf(item), 1); },
    replaceWith(next) { rows[rows.indexOf(item)] = own(next); }
  });
  return {rows, append: item => rows.push(own(item))};
}
const texts = table => table.rows.map(item => item.cells.map(c => c.innerHTML));

test('unchanged cells stay in the document so a selection survives', () => {
  const table = body();
  syncRows(table, [row(['PPS','Selected','1 s'],'selected'), row(['192.0.2.5','Unselectable','5 s'])]);
  const kept = table.rows[1], state = kept.cells[1], node = state.childNodes[0];
  syncRows(table, [row(['PPS','Combined','2 s']), row(['192.0.2.5','Unselectable','6 s'])]);
  assert.equal(table.rows[1], kept);
  assert.equal(kept.cells[1], state);
  assert.equal(state.childNodes[0], node);
  assert.equal(table.rows[0].className, '');
  assert.deepEqual(texts(table), [['PPS','Combined','2 s'], ['192.0.2.5','Unselectable','6 s']]);
});

test('rows are added, removed and replaced when their shape changes', () => {
  const table = body();
  syncRows(table, [row(['a','b']), row(['c','d']), row(['e','f'])]);
  syncRows(table, [row(['a','b','x'])]);
  assert.deepEqual(texts(table), [['a','b','x']]);
  syncRows(table, [row(['a','b','x']), row(['g','h','i'])]);
  assert.deepEqual(texts(table), [['a','b','x'], ['g','h','i']]);
  syncRows(table, []);
  assert.equal(table.rows.length, 0);
});
