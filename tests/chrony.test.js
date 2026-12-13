'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {byError} = require('../web/chrony.js');

test('time sources are ordered by error with unmeasured sources last', () => {
  const sources = [{name:'far',error:2e-3}, {name:'lost',error:null}, {name:'pps',error:1e-7},
    {name:'new'}, {name:'lan',error:4e-5}, {name:'tie',error:4e-5}];
  const copy = [...sources];
  assert.deepEqual(byError(sources).map(source => source.name), ['pps','lan','tie','far','lost','new']);
  assert.deepEqual(sources, copy);
  assert.deepEqual(byError([]), []);
});
