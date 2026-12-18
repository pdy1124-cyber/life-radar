// Proposed helper; wire into app.js and all content export consumers.
// now must be checked again at render, copy, queued job execution and publish.
function numberGate(item, now = Date.now()) {
  const states = new Set(['OPEN', 'CLOSE', 'PRE_OPEN', 'HOLIDAY']);
  const timestamp = s => typeof s === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(s) ? Date.parse(s) : NaN;
  const until = timestamp(item.valid_until);
  const observed = timestamp(item.observed_at);
  const quote = timestamp(item.quote_at);
  if (item.publishable !== true || item.stale || !states.has(item.status)) return false;
  if (![until, observed, quote, now].every(Number.isFinite)) return false;
  return quote <= observed && observed <= now && now < until;
}
if (typeof module !== 'undefined') module.exports = {numberGate};
