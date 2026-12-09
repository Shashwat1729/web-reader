#!/usr/bin/env python3
"""Retry/politeness behaviour of http_get against a local server: transient errors are retried with backoff, Retry-After is
honoured (within a cap), and 403 / 404 / bot-protection challenges are NEVER retried or hammered."""
import sys, os, time, threading, http.server, socketserver, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")); import webread as w
hits = collections.Counter()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def send(s, code, body=b"ok", extra=None):
        s.send_response(code); [s.send_header(k, v) for k, v in (extra or {}).items()]
        s.send_header("Content-Type", "text/html"); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
    def do_GET(s):
        p = s.path.strip("/"); hits[p] += 1
        if p == "flaky": s.send(503) if hits[p] < 3 else s.send(200, b"<p>fine</p>")
        elif p == "ra1": s.send(429, extra={"Retry-After": "1"}) if hits[p] < 2 else s.send(200, b"<p>fine</p>")
        elif p == "ra120": s.send(429, extra={"Retry-After": "120"})
        elif p == "forbidden": s.send(403, b"Forbidden")
        elif p == "cf": s.send(503, b"<html><title>Just a moment...</title></html>", {"cf-mitigated": "challenge"})
        elif p == "missing": s.send(404)
        else: s.send(200)
srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
ok = True
def check(name, c, extra=""):
    global ok; ok &= bool(c); print(("pass  " if c else "FAIL  ") + name + ("  " + extra if not c else ""))
t = time.time(); f = w.http_get(base + "/flaky"); check("503 x2 then 200 is retried with backoff", f.status == 200 and hits["flaky"] == 3, f"{f.status} hits={hits['flaky']}")
t = time.time(); f = w.http_get(base + "/ra1"); check("Retry-After: 1 honoured", f.status == 200 and time.time() - t >= 1.0, f"{f.status} {time.time()-t:.1f}s")
t = time.time(); f = w.http_get(base + "/ra120"); check("Retry-After 120 > cap: not waited, 429 returned", f.status == 429 and time.time() - t < 5 and hits["ra120"] == 1, f"{f.status} {time.time()-t:.1f}s hits={hits['ra120']}")
f = w.http_get(base + "/forbidden"); check("403 never retried", f.status == 403 and hits["forbidden"] == 1, f"hits={hits['forbidden']}")
f = w.http_get(base + "/cf"); check("bot-protection challenge never retried", hits["cf"] == 1, f"hits={hits['cf']}")
f = w.http_get(base + "/missing"); check("404 never retried", hits["missing"] == 1)
r = w.read_url(base + "/cf"); check("challenge reported as failed + bot-check (escalate to the user's browser)", r["verdict"] == "failed" and r.get("gate") == "bot-check", f"{r['verdict']} {r.get('gate')}")
r = w.read_url("file:///etc/hosts"); check("file:// is refused (only http/https are ever read)", r["verdict"] == "failed" and "scheme" in " ".join(r["reasons"]), str(r["reasons"]))
print("ALL PASS" if ok else "FAILURES"); sys.exit(0 if ok else 1)
