const assert = require('node:assert/strict');
const {numberGate} = require('./number_gate');
const good = {status:'OPEN',publishable:true,stale:false,quote_at:'2026-12-17T12:20:00+09:00',observed_at:'2026-12-17T12:20:44+09:00',valid_until:'2026-12-17T12:35:00+09:00'};
const now = Date.parse('2026-12-17T12:20:46+09:00');
const tests = [
  [good, now, true],
  [good, Date.parse(good.valid_until), false],
  [{...good, stale:true}, now, false],
  [{...good, publishable:false}, now, false],
  [{...good, valid_until:null}, now, false],
  [{...good, status:'UNKNOWN'}, now, false],
  [{...good, quote_at:'2026-12-17T12:20:00'}, now, false],
  [{...good, observed_at:'2026-12-17T13:00:00+09:00'}, now, false],
  [{...good, status:'CLOSE', valid_until:'2026-12-18T09:00:00+09:00'}, Date.parse('2026-12-18T09:00:00+09:00'), false]
];
for (const [item,clock,expected] of tests) assert.equal(numberGate(item,clock),expected);
console.log(`PASS ${tests.length}/${tests.length} UI/export gate checks`);
