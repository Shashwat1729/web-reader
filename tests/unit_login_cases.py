#!/usr/bin/env python3
"""LinkedIn-style gate scenarios against a local server: every way a 'sign in' page can appear must be classified correctly."""
import sys, os, threading, http.server, socketserver
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")); import webread as w
P = "".join(f"<p>Real post paragraph {i} with enough words to count as genuine prose content here.</p>" for i in range(6))
OV = '<div class="authwall modal" role="dialog"><h2>Sign in to view more content</h2><p>Join now</p></div>'
HEAD = lambda d="": f'<html><head><title>Jane on LinkedIn: launch</title><meta property="og:description" content="{d}"></head><body>'
pages = {
 "a": (302, {"Location": "/authwall?trk=x"}, ""),
 "authwall": (200, {}, '<html><head><title>LinkedIn Login, Sign in | LinkedIn</title></head><body><main><h1>Sign in</h1><p>Stay updated on your professional world</p><form><input name=session_key><input type=password><button>Sign in</button></form><p>New to LinkedIn? Join now</p></main></body></html>'),
 "b": (999, {}, "<html><body>Request denied</body></html>"),
 "c": (200, {}, HEAD("Great news today about our launch") + OV + '<article><p>Great news today about our launch and what comes next for the team, we have been working…</p><button>…see more</button></article></body></html>'),
 "d": (200, {}, HEAD() + OV + f'<article><h1>Jane</h1>{P}</article></body></html>'),
 "e": (200, {}, HEAD("Great news about the launch.") + '<div id="app"></div><script>/*app*/</script></body></html>'),
 "f": (200, {}, HEAD() + OV + '<article><p>Excited to share that we shipped the new release today. Thanks to everyone on the team who made it happen, it was a real group effort and I am proud of what we built together.</p></article></body></html>'),
 "g": (200, {}, '<html><head><title>Sign in</title></head><body>' + OV + '<main><h1>Sign in to LinkedIn</h1><form><input type=password></form></main></body></html>'),
 "h": (200, {}, HEAD() + OV + '<article><p>Excited to share that we shipped the new release today and the whole team worked so hard on it, with details to come in the next</p></article></body></html>'),
}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def do_GET(s):
        c, h, b = pages.get(s.path.split("?")[0].strip("/"), (404, {}, "")); b = b.encode()
        s.send_response(c); [s.send_header(k, v) for k, v in h.items()]; s.send_header("Content-Type", "text/html"); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)
srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
EXPECT = {  # key: (allowed verdicts, gate must be in, body must contain)
 "a": (["failed"], ["login"], None),           # redirected to an authwall: nothing served
 "b": (["failed"], ["bot-check"], None),       # LinkedIn's HTTP 999
 "c": (["partial"], ["login"], "Great news"),  # snippet cut by 'see more' under overlay
 "d": (["ok"], [""], "paragraph 5"),           # full post under overlay, nothing hidden
 "e": (["partial", "failed"], None, None),     # JS shell, only og:description
 "f": (["ok"], [""], "group effort"),          # short but complete post under overlay
 "g": (["failed"], ["login"], None),           # the page IS the sign-in form
 "h": (["partial"], ["login"], "shipped"),     # visible text cut mid-sentence
}
bad = 0
for k, (verdicts, gates, must) in EXPECT.items():
    r = w.read_url(f"{base}/{k}"); errs = []
    if r["verdict"] not in verdicts: errs.append(f"verdict {r['verdict']} not in {verdicts}")
    if gates is not None and (r.get("gate") or "") not in gates: errs.append(f"gate {r.get('gate')!r} not in {gates}")
    if must and must.lower() not in r["body"].lower(): errs.append(f"missing {must!r}")
    if r["verdict"] == "failed" and r["body"].strip(): errs.append("failed result carries body text")
    bad += bool(errs); print(("FAIL " if errs else "pass ") + f"{k} {r['verdict']:<8} gate={r.get('gate') or '-':<10} {r['words']:>3}w " + ("<- " + "; ".join(errs) if errs else ""))
print("ALL PASS" if not bad else f"{bad} FAILED"); sys.exit(1 if bad else 0)
