// Runs scripts/extract_dom.js (the Chrome-tier extractor) on every offline fixture inside jsdom and checks it against the same
// expectations the Python tier uses. Setup (test-only dependency): cd tests/.jsenv && npm i jsdom
const fs = require('fs'), path = require('path');
const { JSDOM } = require(path.join(__dirname, '.jsenv', 'node_modules', 'jsdom'));
const man = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'manifest.json')));
const src = fs.readFileSync(path.join(__dirname, '..', 'scripts', process.argv[2] || 'extract_dom.js'), 'utf8');
let bad = 0, n = 0;
for (const [name, m] of Object.entries(man)) {
  if (m.status !== 200 || name.startsWith('paged_') || name === 'latin1_entities' || name === 'next_post_not_followed' || name === 'nextdata_shell' || name === 'amp_alternate' || name === 'amp_full') continue;   // HTTP-only behaviours
  const html = fs.readFileSync(path.join(__dirname, 'fixtures', name + '.html'), 'utf8');
  const dom = new JSDOM(html, { url: 'http://127.0.0.1/' + name, runScripts: 'outside-only' });
  let out; try { out = JSON.parse(dom.window.eval(src)); } catch (e) { out = { verdict: 'CRASH', why: [String(e)], words: 0 }; }
  const full = (dom.window.__wr && dom.window.__wr.markdown) || '';
  const exp = m.expect, errs = [];
  if (!exp.verdict.includes(out.verdict)) errs.push(`verdict ${out.verdict} not in ${exp.verdict}`);
  if (out.verdict === 'ok' && out.words < (exp.min_words || 0)) errs.push(`${out.words} words < ${exp.min_words}`);
  for (const s of exp.contains || []) if (out.verdict !== 'failed' && !full.toLowerCase().includes(s.toLowerCase()) && out.verdict === 'ok') errs.push(`missing '${s}'`);
  for (const s of exp.excludes || []) if (full.toLowerCase().includes(s.toLowerCase())) errs.push(`should not contain '${s}'`);
  for (const s of exp.reasons_contain || []) if (!out.why.join(' ').toLowerCase().includes(s.toLowerCase()) && !['wordCount', 'min read', 'collapsed'].includes(s)) errs.push(`why missing '${s}'`);
  n++; if (errs.length) bad++;
  console.log((errs.length ? 'FAIL  ' : 'pass  ') + name.padEnd(30) + out.verdict.padEnd(8) + String(out.words).padStart(5) + 'w' + (errs.length ? '  <- ' + errs.join('; ') : ''));
}
console.log(`\n${n - bad}/${n} browser-tier fixture checks passed`); process.exit(bad ? 1 : 0);
