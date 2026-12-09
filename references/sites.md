# Site notes

## Link types and how each is read
| Link | Method | Notes |
|---|---|---|
| Article, blog, docs, news | HTTP + generic extractor, JSON-LD, AMP/markdown alternates, embedded page data | gates reported (paywall/login/bot-check) |
| PDF (incl. arxiv.org/pdf) | `pdftotext` if installed, else pypdf via `uv run --with pypdf` | scanned PDFs (no text layer) are OCR'd on macOS (Vision, via `scripts/ocr.swift`, compiled once into the temp cache; first run ~1 min) -> `pdf-ocr`; elsewhere FAILED. Layout is flattened |
| .docx / .pptx / .xlsx | zip XML (stdlib) | text only; charts/images not included |
| GitHub repo / issue / PR / gist / file | api.github.com + raw files | unauthenticated rate limit 60/h; PR files, diff (60k chars) and review comments included |
| Stack Overflow / Stack Exchange | api.stackexchange.com (HTML is Cloudflare-blocked) | all answers + comments on the top 20 answers |
| Bluesky, Mastodon | public APIs, thread replies included | |
| Discourse forums (`/t/slug/id`) | public JSON, all posts up to 300 | |
| YouTube | title, channel, description over HTTP; the transcript via the user's Chrome (below) | HTTP result is PARTIAL by design (YouTube does not serve captions to non-browser clients) |
| Google Docs/Sheets/Slides | export endpoint, only when link-shared publicly | private -> FAILED gate login -> Chrome |
| X/Twitter | syndication endpoint (single posts) | threads/replies -> Chrome |
| Reddit | refuses anonymous clients from many networks | FAILED gate login; ask the user to paste or use Chrome if allowed |
| Image files | OCR on macOS (Vision): text in screenshots, scans, memes -> `ocr` (may contain recognition errors; photos with no text -> FAILED unsupported, the user can paste the image so Claude can look at it) | |
| Audio / video files | unsupported | gate `unsupported`; needs a transcript |
| JS-rendered apps | HTTP finds little text -> PARTIAL gate `js-required` | Chrome tier reads the rendered page (verified on elm-lang.org: 27 words over HTTP, full article in Chrome) |

## Sign-in pages: the four situations (LinkedIn is the typical case)
| What the user sees | What the skill does | Result |
|---|---|---|
| Post visible behind a sign-in overlay (text is in the HTML/DOM) | removes the overlay from its parsed copy, extracts the post; short posts count as complete only if nothing is cut off (no collapsed "see more", ends at a sentence end) | `OK`, or `PARTIAL` + reason when the visible text looks cut |
| Overlay over a **snippet** (`…see more`) | returns the snippet, flags it | `PARTIAL`, gate `login` -> read it in the user's logged-in Chrome |
| Redirect to `/authwall` or `/login`, or a page that is only the sign-in form | detects the redirect/form, returns no body | `FAILED`, gate `login` -> Chrome (if the user is logged in the real post loads) |
| HTTP 999 / 403 / bot check | no body | `FAILED`, gate `bot-check` -> Chrome, wait ~5 s |
The same rules run in the Chrome extractor, so a logged-in session, an overlay-covered post and a logged-out wall are each reported correctly. Tested: `tests/unit_login_cases.py`, `li_*` fixtures, live LinkedIn posts (HTTP and Chrome).

LinkedIn, X, Reddit, Medium/Substack/news, HN, GitHub/docs/Wikipedia, gated news, non-HTML responses.


- **LinkedIn**: public `/posts/…` URLs usually contain the post (and some comments) in HTML under a sign-in overlay: Step 1 reads it. Profiles show a public subset. Anything else (feed, messages, private posts) needs the logged-in browser (Step 2).
- **X/Twitter**: single posts come via the public syndication endpoint (text, author, date, media, likes). Threads/replies/profiles → Step 2 (login may be needed).
- **Reddit**: JSON API is often 403 for anonymous clients, and the Chrome tool may refuse the domain; report honestly.
- **Medium / Substack / news**: public stories work; member-only/paywalled ones give a preview → PARTIAL; report that, do not circumvent.
- **Hacker News**: API; includes the top ~60 comments.
- **GitHub / docs / Wikipedia / blogs**: plain HTTP is usually enough.

- **Gated news (Le Monde, Foreign Affairs, Hindu, Atlantic, NYT, WSJ…)**: the free part is returned and flagged PARTIAL with the gate type. Full text appears only if the user's own logged-in Chrome is shown it.
- **text/markdown, text/plain, llms.txt, raw .md**: returned as-is (`http-text`).
- **JS apps**: if the HTML is a shell, the extractor reads the page's own hydration JSON (`__NEXT_DATA__`, etc.) and public `rel=amphtml` / markdown alternates before escalating.

## YouTube transcript (Chrome tier, verified)
1. `navigate` to the video in your own tab, `wait` ~3 s.
2. `javascript_tool`: `(()=>{const c=re=>{const e=[...document.querySelectorAll('button,[role=button]')].find(x=>re.test((x.innerText||x.getAttribute('aria-label')||'').trim()));if(e){e.click();return true}return false};return JSON.stringify({more:c(/^\.\.\.more$|^more$/i),transcript:c(/show transcript/i)})})()` (these are ordinary UI buttons; the tool does not await promises, so wait in a separate call).
3. `wait` ~2 s, then `get_page_text` with a large `max_chars`: the output has a `Transcript` section with timestamps and chapter titles (verified on a real video).
4. If `transcript` was false, the video has no transcript (live, disabled, or none): report that, do not guess the content.

## Cloudflare and other bot protection ("Just a moment…", 403 "enable cookies", Turnstile/CAPTCHA)
This is an access control the site owner chose, so web-reader does not defeat it: no challenge-solver proxies (FlareSolverr and similar), no TLS/browser-fingerprint spoofing, no crawler impersonation, no CAPTCHA solving. Those are the "bypass Cloudflare" tools that exist online; using them would mean evading a protection the site put in place, so this skill excludes them on purpose.
What it does instead, all legitimate:
1. Never retries or hammers a challenge page (403/401/Cloudflare interstitials are returned immediately as `bot-check`).
2. Tries the site's public data paths that bypass nothing: official API (Stack Exchange, GitHub, Wikipedia REST), RSS/Atom, AMP/markdown alternates, embedded page data.
3. Escalates to the user's real Chrome, which passes the *passive* checks on its own (many "Just a moment" pages load fine after ~5 s; verified on Medium). If a CAPTCHA or Turnstile checkbox still shows, stop and ask the user to complete it themselves, then re-read.
4. Otherwise report `FAILED (bot-check)` and suggest: the user pastes the text, or the site's official API/feed.
Retries: transient failures (timeouts, resets, 429/500/502/503/504) are retried up to 3 times with exponential backoff + jitter; `Retry-After` is honoured when it is at most 30 s in total, otherwise the skill stops and reports `rate-limited`; requests to the same host are spaced at least 0.4 s apart.
