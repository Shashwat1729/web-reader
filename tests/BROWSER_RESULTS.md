# Browser-tier (Claude in Chrome) test log

The Chrome tier is driven by Claude through MCP tools, so it cannot run from `run_tests.py`. Re-run these by hand after changing `extract_dom.js` or the SKILL.md browser steps. Last run: 2026-12-09, real logged-in Chrome.

| URL | Plain HTTP result | Browser result | Verdict |
|---|---|---|---|
| medium.com/@karpathy | 403 | redirected to author subdomain; story list extracted (`extract_dom.js`, 94 words, no overlays) | OK |
| stackoverflow.com/questions/231767/... | 403 Cloudflare "Just a moment" | first read right after navigate: empty. After a 5 s wait: full question + answers (83k chars via `get_page_text`) | OK (**wait after navigate**) |
| linkedin.com/posts/ishtiaqmarwat_... | OK | `get_page_text`: post + 39 comments, overlay ignored | OK |
| linkedin.com/posts/satyanadella_...mattergen | OK | `extract_dom.js`: author, date, 909 words body, 914 words comments, 26 clean links, overlay detected & ignored (`wall="Sign in to view"`, 34 overlay-ish nodes) | OK |
| karpathy.medium.com/software-2-0-... (public story) | 403 | `get_page_text` + shipped `extract_dom.js`: verdict ok, 2461 words, 21 links, `window.__wr` slices readable | OK |
| medium.com/engineering-playbook/...-2a52dfd5273b (member-only) | 403 | shipped `extract_dom.js`: verdict **partial**, 265 words, wall "Member-only story" (preview only; nothing circumvented) | PARTIAL (reported) |
| linkedin.com/posts/satyanadella_...?utm_source=share&utm_medium=member_desktop&rcm=… | OK (utm params ignored) | shipped `extract_dom.js` verbatim: url cleaned of utm params, verdict ok, overlay present & ignored | OK |
| nytimes.com/2026/12/08/... | 403 | headline, standfirst, byline only (~3.3k chars): paywall-truncated | PARTIAL (reported, not circumvented) |
| reddit.com/r/programming/top | API 403 | navigate refused by the tool ("not allowed due to safety restrictions") | FAILED, report to user |

## Bugs found by this log (all fixed, with offline regression fixtures)
1. Overlay removal by index path shifted siblings and deleted the real article (0 words). Now maps by document-order index and never removes a node that contains `<article>/<main>` (`overlay_wrapper`).
2. `[aria-hidden=true]` removal deleted LinkedIn's real content, since sites set it on the background while a modal is open. No longer used (`aria_hidden_content`).
3. Output with `?trk=…` / `session_redirect=…` URLs was blocked by the browser tool's filter and is noise anyway. Tracking params and sign-in links are now stripped in both extractors.
4. `javascript_tool` truncates its output at ~1000 chars (measured with 1200/4000/20000-char strings). The script now returns a compact diagnostic with a `verdict`, and the full result is read in slices from `window.__wr`; the body text comes from `get_page_text` (up to 50k chars).
5. The shipped file also needed a `verdict` so Claude doesn't have to guess ok vs partial; rules mirror `webread.py assess()`.

## Gated-news pass (2026-12-10, Chrome, read-only, user's session)
DOM text vs Step-1 HTTP result (`gated_dataset.json`, visible set):
- New Yorker, Wired, Foreign Affairs, Le Monde, Hindu, Atlantic: Chrome rendered the same text HTTP had (Le Monde and Foreign Affairs end in their own gate prompt -> now PARTIAL).
- Atlantic: HTTP 403 (bot-check); Chrome loaded ~350 words only (no subscription in session) -> partial.
- Business Insider, STAT: Chrome DOM much shorter (10 / 25 words, JS-rendered); HTTP got more. Server-gated content is not retrievable by either tier and is reported as such.
- Not verified live: the new `extract_dom.min.js` build (verified only in jsdom against 28 fixtures, `node tests/js_parity.js extract_dom.min.js`).

## LinkedIn post, live Chrome, new extract_dom.min.js (2026-12-10)
satyanadella/advancing-the-new-era-of-work-with-copilot: verdict ok, 855 words, author + date present, 34 overlay nodes ignored, comments captured. wall phrase 'Sign in to view' noted but content complete.

## JS-rendered page (2026-12-10)
elm-lang.org/news/proofs-for-free: HTTP 27 words (PARTIAL, gate js-required) -> Chrome get_page_text returned the complete article (~1500 words). Escalation path verified.

## More Chrome-tier pages (2026-12-10)
- Medium (karpathy Software 2.0): get_page_text returned the full story; with max_chars=3000 it printed "[output truncated at 3000 of 13626 characters" -> the truncation rule in SKILL.md works as designed (raise max_chars).
- Notion product page (client-rendered marketing page): full text returned.
- Chrome refuses some domains (reddit.com, some news sites); those are reported, not bypassed.
