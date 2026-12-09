# web-reader

[![tests](https://github.com/Shashwat1729/web-reader/actions/workflows/tests.yml/badge.svg)](https://github.com/Shashwat1729/web-reader/actions/workflows/tests.yml) [![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**A Claude Code skill that reads any URL as clean Markdown, and tells you honestly when it could not.**

Paste a link. Claude fetches the real content (article text, author, date, links, comments), then answers your actual question about it. It tries the cheap, reliable routes first (site APIs, plain HTTP, embedded page data, PDFs, OCR), escalates to **your own logged-in Chrome** when the page needs it, and reports `OK`, `PARTIAL` or `FAILED` with the reason. It never invents text for a page it could not read, and it never defeats paywalls, logins or bot protection.

```
You:    summarise https://www.linkedin.com/posts/...        (a post behind a "Sign in to view" overlay)
Claude: [web-reader] method=http  verdict=OK  855 words  -> answers from the real post text

You:    what does this article say? https://www.lemonde.fr/...   (paywalled)
Claude: [web-reader] verdict=PARTIAL gate=paywall: ~15% of the article is visible; the ending is not.
        Here is what the visible part says ... (does not guess the rest)
```

## Why this exists

Fetching "a webpage" fails in many different ways, and most tools hide it: they return a login form, a cookie banner, a 403 page or a teaser and call it content. web-reader is built around **completeness checks** and **honest verdicts**:

- **Truncation is detected, not accepted.** Output is delivered in chunks that end with an explicit `END OF CONTENT: N words, sha1` marker, so Claude knows whether it has read everything.
- **Incomplete pages are flagged** from many signals: declared word count / paywall markup (JSON-LD), "N min read" vs extracted length, text ending in "Read more" / "…", multilingual gate prompts at the end ("Il vous reste 84 % de cet article", "Weiterlesen mit…", "Subscribe to continue"), collapsed "see more" controls, cut-off transfers.
- **Overlays are handled in the parsed copy**, never by clicking: a post that sits under a sign-in overlay is read from the HTML; a sign-in redirect or login-only page is reported as `FAILED (login)`.

## What it can read

| Link | How |
|---|---|
| Articles, blogs, docs, news, any unknown site | HTTP + generic main-content extraction, JSON-LD / OpenGraph, feeds, multi-page stitching, AMP / markdown alternates, embedded page data (`__NEXT_DATA__`…) |
| LinkedIn posts, X, Bluesky, Mastodon, Hacker News | public data / APIs; posts under sign-in overlays are read from the HTML |
| Wikipedia | Wikimedia REST API (full article, no rate-limit fights) |
| GitHub repos, issues, PRs (diff + review comments), gists, files | GitHub API / raw files |
| Stack Overflow & Stack Exchange | official API (the HTML is usually Cloudflare-blocked) |
| Discourse forums | public JSON, all posts |
| PDFs | `pdftotext` or `pypdf` (via `uv`); scanned PDFs via OCR on macOS |
| Images | OCR on macOS (Apple Vision) |
| .docx / .pptx / .xlsx | text from the file's XML (stdlib) |
| Public Google Docs / Sheets / Slides | export endpoints (only if shared "anyone with the link") |
| YouTube | title + description over HTTP; **full transcript through your Chrome** |
| JS-rendered apps, bot-checked pages, login-gated pages | **your logged-in Chrome** via the Claude in Chrome extension |

## Install

```bash
git clone https://github.com/Shashwat1729/web-reader ~/.claude/skills/web-reader
```

Requirements: Python 3.9+ (standard library only). Optional: `pdftotext` (poppler) or [`uv`](https://github.com/astral-sh/uv) for PDFs; macOS + Xcode command-line tools for OCR; the [Claude in Chrome](https://claude.ai/chrome) extension for the browser tier. Project-local install: clone into `<project>/.claude/skills/web-reader`.

## Use

Just paste a URL in Claude Code; the skill triggers on its description. You can also run the reader directly:

```bash
python3 scripts/webread.py "https://example.com/article"            # Markdown + status header
python3 scripts/webread.py URL --json                               # structured result
python3 scripts/webread.py URL --chunk 2                            # next chunk of a long page (cached, no refetch)
python3 scripts/webread.py URL --extras                             # include related links / references / footer
python3 scripts/webread.py --html saved.html                        # read a saved page
```
Exit codes: `0` OK, `2` PARTIAL, `3` FAILED.

## How it works

```
URL ─► site handler / API ─► HTTP + HTML (JSON-LD, OG, feeds, AMP, embedded data) ─► completeness + gate checks
                                                    │ PARTIAL / FAILED
                                                    ▼
                         your logged-in Chrome (get_page_text + scripts/extract_dom.min.js verdict)
                                                    │ still walled
                                                    ▼
                              honest report: what was read, what is missing, why
```

- `SKILL.md` is short on purpose (it is loaded into the model's context); detail lives in `references/` and is read only when needed ([browser tier](references/browser-tier.md), [per-site notes](references/sites.md), [maintenance](references/maintenance.md)).
- `scripts/webread.py` is the extractor; `scripts/sources.py` holds the site/API, PDF, OCR and Office readers; `scripts/extract_dom.js` (+ `.min.js`) runs the same completeness rules inside your real Chrome page; `scripts/ocr.swift` is the macOS Vision helper.
- Politeness: one fetch per URL (cached), exponential backoff with jitter on transient errors, `Retry-After` honoured (max 30 s), requests to one host spaced, 403/404/bot-protection pages never retried.

## What it deliberately does *not* do

It respects access controls. It will **not** solve CAPTCHAs, run Cloudflare-challenge solvers, spoof browser fingerprints or crawlers, use archive/paywall mirrors, or enter credentials. Paywalled pages come back `PARTIAL` with the free part; bot-checked pages come back `FAILED (bot-check)` and Claude uses your real browser (which passes passive checks on its own) or asks you to paste the text. Reddit refuses anonymous clients and the Chrome tool does not open it, so it is reported as login-gated.

## Tests and results

```bash
python3 tests/run_tests.py            # 42 offline fixtures (~1 s)
python3 tests/unit_handlers.py && python3 tests/unit_login_cases.py && python3 tests/unit_sources.py \
  && python3 tests/unit_retry.py && python3 tests/test_gate_patterns.py
python3 tests/run_tests.py --live     # 100+ real URLs (LinkedIn, Medium, news, docs, PDFs, GitHub, ...)
node tests/js_parity.js               # the Chrome-tier extractor against every fixture in jsdom (see CONTRIBUTING)
python3 tests/groundtruth.py --set hidden --seed 1   # completeness vs independent reference text
```

- Completeness vs ground truth on pages the skill was not tuned on: 89-98 % complete, mean recall about 0.97, versus 75-78 % for trafilatura / readability-lxml on the same pages in our comparison.
- An agent evaluation (with vs without the skill) is in [tests/EVALS.md](tests/EVALS.md). The skill's clear win is gated and overlay pages; both agents were honest about gaps.
- Limits of these numbers: the live dataset drifts as sites change, grading is by the author, and the Chrome tier was verified by hand on a modest number of pages ([tests/BROWSER_RESULTS.md](tests/BROWSER_RESULTS.md)).

## Known limits

Hard paywalls, private content and bot-protected pages are only as readable as *your own* logged-in browser makes them. Reddit and YouTube HTTP transcripts are out of reach without evading protections. OCR needs macOS. Layout of PDFs (columns, tables) is flattened. No audio/video transcription.

## Contributing & license

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under the [MIT License](LICENSE).
