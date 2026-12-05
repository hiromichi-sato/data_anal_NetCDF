const fs = require('node:fs/promises');
const {performance} = require('node:perf_hooks');

// Per-panel, memory-only cache. Never cache writes, errors, or a file changed mid-request.
function createPlotRunner(execute, {maxEntries = 4, maxBytes = 8 * 1024 * 1024} = {}) {
  const entries = new Map();
  let bytes = 0;
  async function stamp(file) {
    const stat = await fs.stat(file, {bigint: true});
    return [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].map(String).join(':');
  }
  async function run(request, python) {
    if (request.action !== 'plot') return execute(request);
    const started = performance.now();
    const before = await stamp(request.path);
    const key = JSON.stringify([python, before, request]);
    if (entries.has(key)) {
      const entry = entries.get(key);
      entries.delete(key); entries.set(key, entry);
      return {...entry.result, performance: {cacheHit: true, elapsedMs: performance.now() - started}};
    }
    const result = await execute(request);
    if (before === await stamp(request.path)) {
      const size = Buffer.byteLength(JSON.stringify(result));
      if (size <= maxBytes) {
        if (entries.has(key)) bytes -= entries.get(key).size;
        entries.set(key, {result, size}); bytes += size;
        while (entries.size > maxEntries || bytes > maxBytes) {
          const oldest = entries.keys().next().value;
          bytes -= entries.get(oldest).size; entries.delete(oldest);
        }
      }
    }
    return {...result, performance: {cacheHit: false, elapsedMs: performance.now() - started}};
  }
  run.clear = () => {entries.clear(); bytes = 0;};
  return run;
}
module.exports = {createPlotRunner};
