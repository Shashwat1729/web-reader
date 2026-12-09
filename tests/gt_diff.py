#!/usr/bin/env python3
"""Show which reference sentences are missing from our extraction. usage: gt_diff.py <id-substring> [--set visible]"""
import sys, re, groundtruth as g
key = sys.argv[1]; which = sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else "visible"
for c in g.cases(which, int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 1):
    if key in c["id"] or key in c["url"]:
        r = g.w.read_url(c["url"]); got = g.toks(g.md_plain(r["body"])); gs = g.shingles(got)
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", c["ref"]) if len(g.toks(s)) >= 6]
        miss = [s for s in sents if len(g.shingles(g.toks(s)) - gs) > 0.5 * max(1, len(g.shingles(g.toks(s))))]
        print(f"== {c['url']}  verdict={r['verdict']} ref={len(g.toks(c['ref']))}w got={len(got)}w  missing sentences: {len(miss)}/{len(sents)}")
        for s in miss[:12]: print("  MISSING:", s[:170])
        print("  TAIL of ref:", c["ref"].strip()[-160:].replace("\n", " "))
        print("  TAIL of got:", r["body"].strip()[-160:].replace("\n", " "))
