# Browser tier (Claude in Chrome)

Contents: procedure, what it can/cannot do, walls.

## Procedure

Use when Step 1 is PARTIAL/FAILED, or the user needs something only the rendered/logged-in page shows. The browser already holds the user's sessions, so **never ask them to log in again unless the page is actually walled for them**. (If the `mcp__claude-in-chrome__*` tools are deferred, load them first with one ToolSearch call: `select:mcp__claude-in-chrome__tabs_context_mcp,mcp__claude-in-chrome__navigate,mcp__claude-in-chrome__get_page_text,mcp__claude-in-chrome__javascript_tool,mcp__claude-in-chrome__tabs_close_mcp` and the claude-in-chrome skill rules apply.)

1. `tabs_context_mcp` (createIfEmpty) → `navigate` to the URL in **your own new tab**.
2. **Wait ~3-5 s** (`computer` action `wait`) for client rendering or a passive browser check to finish. Many "403 / Just a moment" pages from Step 1 load fine here. If the title still says "Just a moment" / the page is a CAPTCHA, stop (see below).
3. **Read the text with `get_page_text`** with a large `max_chars` (e.g. 60000). If the output contains `[output truncated` or ends mid-sentence, call it again with a larger limit; never accept truncated text as the whole page. It picks `<article>`/main and ignores overlays.
4. **Get a verdict and diagnostics** by running `scripts/extract_dom.js` through `javascript_tool` (Read `scripts/extract_dom.min.js`, the minified identical build, and send its contents unchanged; `extract_dom.js` is the readable source). IMPORTANT: `javascript_tool` output is truncated at about 1000 characters, so the script returns only a compact JSON `{url, verdict ok|partial|failed, why[], title, author, date, words, wall, overlays, chars}` and keeps the full result in `window.__wr = {markdown, comments, extras, links}`. Use its `verdict` for the completeness statement: e.g. LinkedIn shows a "Sign in to view" overlay over a complete post → still `ok`; a Medium member-only story → `partial`.
5. Need the structured Markdown with links, or the links/comments list? Read slices of `window.__wr`, several in ONE `browser_batch`: `window.__wr.markdown.slice(0,900)`, `.slice(900,1800)`, … (or `window.__wr.links.join("\n")`). Only do this when `get_page_text` is not enough.
6. Check `verdict`/`why`: a `partial` with a gate-prompt or declared-paywall reason means the free part only. Collapsed 'See more' / 'Show more replies' buttons are benign UI: you may click them (never login/subscribe/accept buttons), then re-run. Long feeds/threads load lazily: scroll (`computer` action `scroll`) and re-read only if the user needs more.
7. Close the tab you opened when done.

What the browser tier can and cannot do: it returns what the user's own logged-in session is shown, plus content already present in the DOM under an overlay. It cannot, and must not, get content the server withholds (hard paywalls return only the teaser: report PARTIAL).

If the page is still walled (login form, paywall teaser, CAPTCHA/"verify you are human"), **stop and report it**. Do not solve CAPTCHAs, do not enter credentials, do not try to defeat paywalls, scraping-protection or other access controls, and do not use archive/"unpaywall" mirrors to get around a paywall. If the user is logged in, the session simply gives you what they can see; if they are not, say they need to log in in Chrome, then retry.

Dialog caution: never click things that raise `alert/confirm/prompt`.

