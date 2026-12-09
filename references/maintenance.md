# Testing / maintenance


`python3 tests/run_tests.py` (offline fixtures, ~1 s), `python3 tests/run_tests.py --live` (~48 real URLs in `tests/dataset.json`; `-c linkedin`, `-k medium`, `--report out.md`), `python3 tests/unit_handlers.py`, `python3 tests/test_gate_patterns.py`. The Chrome extractor runs against every fixture in jsdom: `cd tests/.jsenv && npm i jsdom`, then `node tests/js_parity.js [extract_dom.min.js]`. Completeness vs independent ground truth: `tests/groundtruth.py` (visible and hidden sets), `tests/gated_dataset.json` (paywalled/gated sites). After editing `extract_dom.js` regenerate the min build: `tests/.jsenv/node_modules/.bin/terser scripts/extract_dom.js --compress side_effects=false,unused=false --mangle -o scripts/extract_dom.min.js`. Live Chrome results: `tests/BROWSER_RESULTS.md`.

`python3 tests/unit_login_cases.py` covers every sign-in/authwall situation against a local server.

`python3 tests/unit_sources.py` covers the API handlers (Stack Exchange, GitHub, Bluesky, Google Docs, YouTube) with mocked responses; `dataset.json` has live URLs for each link type.

`python3 tests/unit_retry.py` checks backoff, Retry-After and the no-retry rules for 403/404/challenges.
