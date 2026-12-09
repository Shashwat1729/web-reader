# Contributing

Thanks for helping make web-reader more reliable. The one rule that matters: **an honest "partial" or "failed" is always better than a confident wrong answer.**

## Ground rules
- Standard library only for the core scripts (Python 3.9+). Optional helpers (`pdftotext`/`uv`, macOS Swift OCR) must degrade gracefully.
- No access-control circumvention: no CAPTCHA solving, challenge-solver proxies, fingerprint/crawler spoofing, paywall mirrors, or credential entry. PRs adding these will be closed.
- Every bug fix or new site handler needs a regression test: an offline fixture in `tests/fixtures/` (+ entry in `manifest.json`) or a mocked-API test in `tests/unit_sources.py`.
- Keep `SKILL.md` short (it is loaded into the model's context). Put detail in `references/`.

## Workflow
```bash
python3 tests/run_tests.py          # offline fixtures (~1 s)
python3 tests/unit_handlers.py && python3 tests/unit_login_cases.py && python3 tests/unit_sources.py && python3 tests/unit_retry.py && python3 tests/test_gate_patterns.py
python3 tests/run_tests.py --live   # real URLs (network; sites change, so a failure may be drift)
cd tests/.jsenv && npm i jsdom && cd ../.. && node tests/js_parity.js    # Chrome-tier extractor in jsdom
```
After editing `scripts/extract_dom.js`, rebuild the minified copy:
`npx terser scripts/extract_dom.js --compress side_effects=false,unused=false --mangle -o scripts/extract_dom.min.js`

The gate-prompt phrase list lives in `scripts/gate_patterns.json` and is embedded in `extract_dom.js`; `tests/test_gate_patterns.py` keeps both in sync.
