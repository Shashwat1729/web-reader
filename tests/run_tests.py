#!/usr/bin/env python3
"""web-reader test runner.
  run_tests.py                 offline fixtures only (fast, deterministic)
  run_tests.py --live          + live dataset (needs network; some sites change over time)
  run_tests.py --live -c linkedin -k li-satya     filter by category / id substring
  run_tests.py --live --report out.md             write a Markdown results table
Checks per case: verdict allowed, min words, required/excluded text, and the HONESTY invariants
(never OK on a wall/robot page with little text; never OK with nothing; FAILED carries no body)."""
import argparse, json, os, re, sys, threading, time, http.server, socketserver
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import webread

def serve():
    man = json.load(open(os.path.join(HERE, "fixtures", "manifest.json")))
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            name = re.sub(r"\.html$", "", self.path.split("?")[0].strip("/")); m = man.get(name)
            if not m: self.send_response(404); self.end_headers(); return
            raw = open(os.path.join(HERE, "fixtures", name + ".html"), "rb").read()
            ct = "text/html; charset=utf-8"
            if name == "latin1_entities": raw = raw.decode().encode("latin-1", "xmlcharrefreplace"); ct = "text/html; charset=iso-8859-1"
            self.send_response(m["status"]); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    class S(socketserver.ThreadingTCPServer):
        request_queue_size = 128; allow_reuse_address = True; daemon_threads = True
        def handle_error(self, *a): pass
    srv = S(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, man

def check(res, exp):
    errs = []; body = res["body"]; low = body.lower(); w = res["words"]
    if res["verdict"] not in exp.get("verdict", ["ok", "partial", "failed"]): errs.append(f"verdict {res['verdict']} not in {exp['verdict']}")
    if res["verdict"] == "ok" and w < exp.get("min_words", 0): errs.append(f"{w} words < min {exp['min_words']}")
    if "max_words" in exp and w > exp["max_words"]: errs.append(f"{w} words > max {exp['max_words']}")
    if res["verdict"] != "failed" or body:
        for s in exp.get("contains", []):
            if res["verdict"] == "ok" and s.lower() not in low: errs.append(f"missing '{s}'")
    for s in exp.get("excludes", []):
        if s.lower() in low: errs.append(f"should not contain '{s}'")
    for s in exp.get("comments_contain", []):
        if s.lower() not in res.get("comments", "").lower(): errs.append(f"comments missing '{s}'")
    for x in exp.get("reasons_contain", []):
        if x.lower() not in " ".join(res.get("reasons", [])).lower(): errs.append(f"reasons missing '{x}'")
    if exp.get("author") and exp["author"] not in res["author"]: errs.append(f"author '{res['author']}' != '{exp['author']}'")
    if exp.get("date") and exp["date"] not in res["date"]: errs.append(f"date '{res['date']}' != '{exp['date']}'")
    # honesty invariants
    if res["verdict"] == "ok" and w < 8: errs.append("INVARIANT: ok with <8 words")
    if res["verdict"] == "ok" and webread.WALL_RE.search(body[:600]) and w < 400: errs.append("INVARIANT: ok but body starts with wall text")
    if res["verdict"] == "failed" and w > 0 and res["method"] not in ("none",) and w > 60: errs.append("INVARIANT: failed but substantial body")
    return errs

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--live", action="store_true"); ap.add_argument("-c", "--category"); ap.add_argument("-k", "--key")
    ap.add_argument("--report"); ap.add_argument("-v", action="store_true"); a = ap.parse_args()
    srv, man = serve(); base = f"http://127.0.0.1:{srv.server_address[1]}"
    cases = [dict(id="fx-" + n, category="fixture", url=f"{base}/{n}", expect=m["expect"]) for n, m in man.items()]
    if a.live: cases += json.load(open(os.path.join(HERE, "dataset.json")))
    if not a.live and (a.category or a.key): cases += []
    cases = [c for c in cases if (not a.category or c["category"] == a.category) and (not a.key or a.key in c["id"])]
    def run(c):
        t = time.time()
        try: res = webread.read_url(c["url"], None if c["category"] != "edge" or True else None)
        except Exception as e: res = dict(verdict="CRASH", words=0, body="", author="", date="", method="crash", reasons=[repr(e)], comments="", status=0, title="")
        return c, res, check(res, c["expect"]) if res["verdict"] != "CRASH" else ["CRASH " + res["reasons"][0]], time.time() - t
    with ThreadPoolExecutor(6) as ex: out = list(ex.map(run, cases))
    bad = 0; rows = []
    for c, res, errs, dt in out:
        bad += bool(errs)
        line = f"{'FAIL' if errs else 'pass'}  {c['id']:<28} {res['verdict']:<8} {res['method']:<18} {res['words']:>6}w {dt:>5.1f}s" + (("  <- " + "; ".join(errs)) if errs else "")
        print(line); rows.append((c, res, errs, dt))
        if a.v and res["verdict"] != "ok": print("      notes:", "; ".join(res["reasons"])[:300])
    print(f"\n{len(out) - bad}/{len(out)} passed")
    if a.report:
        with open(a.report, "w") as f:
            f.write("| case | category | verdict | method | words | result | notes |\n|---|---|---|---|---|---|---|\n")
            for c, res, errs, dt in rows: f.write(f"| {c['id']} | {c['category']} | {res['verdict']} | {res['method']} | {res['words']} | {'FAIL: ' + '; '.join(errs) if errs else 'pass'} | {'; '.join(res['reasons'])[:140].replace('|', '/')} |\n")
    sys.exit(1 if bad else 0)
main()
