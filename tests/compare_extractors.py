# run with: uv run --no-project --with trafilatura --with readability-lxml python compare_extractors.py <set> <seed>
import sys, json, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import groundtruth as g
import trafilatura
from readability import Document
cs = g.cases(sys.argv[1], int(sys.argv[2]))
def htmlfor(url): return g.w.http_get(url).body
def traf(url):
    h = htmlfor(url); t = trafilatura.extract(h, include_comments=False, include_tables=True, favor_recall=True) or ""
    return dict(verdict="ok" if t else "failed", body=t, reasons=[], method="trafilatura", words=len(t.split()))
def read(url):
    h = htmlfor(url)
    try:
        d = Document(h); t = g.w.text_of(g.w.parse(d.summary()).root, skip_noise=False)
    except Exception: t = ""
    return dict(verdict="ok" if t else "failed", body=t, reasons=[], method="readability", words=len(t.split()))
for name, fn in (("trafilatura(favor_recall)", traf), ("readability-lxml", read)):
    print("=====", name); g.run(cs, show=False, extractor=fn)
