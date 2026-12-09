# Agent evaluation (skill vs no skill), 2026-12-10

Two fresh subagents answered the same five tasks; one was told to follow `SKILL.md`, the other to use plain tools only (curl/python, no skill).
Chrome tools were unavailable to both, so Chrome-escalation cases are out of scope here.

| Task | With skill | Without skill |
|---|---|---|
| T1 Wikipedia (Alan Turing), end of article | correct body end; did not find the External-links heading (extras are omitted by default: wording fixed in SKILL.md) | correct, read raw wikitext |
| T2 LinkedIn post under a sign-in overlay | full post body, author, date, 3 correct main points | only headline/metadata; said it could not retrieve the post, labelled its 3 points as inferred |
| T3 Le Monde (paywalled) | PARTIAL ~15%: reported what is visible and that the ending is missing | inaccessible (HTTP 402), nothing else |
| T4 arXiv PDF (BLEU score) | 28.4, correct | 28.4, correct (extracted PDF streams itself) |
| T5 Stack Overflow (Cloudflare 403 on HTML) | correct, via the Stack Exchange API (51 answers) | correct, found the same API on its own |

Findings: the skill's clear advantage is gated/overlay pages (T2, T3); on plain pages a capable agent without the skill does as well but spends more effort. Both agents were honest about gaps (no fabricated content). One wording gap found and fixed (`--extras`).
Limits of this eval: n=5 tasks, one run each, no Chrome tier, grading by the author.
