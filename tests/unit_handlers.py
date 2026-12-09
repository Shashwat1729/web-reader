#!/usr/bin/env python3
"""Offline unit tests: site handlers with mocked API responses + verdict edge cases."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import webread as w

fails = []
def ok(cond, msg):
    print(("pass  " if cond else "FAIL  ") + msg)
    if not cond: fails.append(msg)

real = w.http_get
def mock(table):
    def g(url, headers=None, timeout=20, _retry=True):
        for k, v in table.items():
            if k in url: return w.Fetched(url, 200, url, json.dumps(v), "application/json")
        return w.Fetched(url, 404, url, "", "")
    w.http_get = g

# Reddit
thread = [{"data": {"children": [{"data": {"title": "Why Rust?", "subreddit": "programming", "author": "alice", "score": 42, "selftext": "Long body text about Rust memory safety and why teams adopt it.", "is_self": True}}]}},
          {"data": {"children": [{"kind": "t1", "data": {"author": "bob", "score": 5, "body": "Top comment", "replies": {"data": {"children": [{"kind": "t1", "data": {"author": "carol", "score": 2, "body": "Nested reply", "replies": ""}}]}}}}]}}]
mock({"reddit.com/r/programming/comments/abc/why_rust.json": thread})
r = w.read_url("https://www.reddit.com/r/programming/comments/abc/why_rust/")
ok(r["verdict"] == "ok" and r["method"] == "reddit-json", "reddit: handler used, ok")
ok("# Why Rust?" in r["body"] and "**u/bob**" in r["body"] and "  - **u/carol**" in r["body"], "reddit: title, comment, nested reply indentation")

# X syndication
tweet = {"text": "hello https://t.co/abc world", "user": {"name": "Jack", "screen_name": "jack"}, "created_at": "2006-03-21T20:50:14.000Z",
         "entities": {"urls": [{"url": "https://t.co/abc", "expanded_url": "https://example.com/x"}]}, "favorite_count": 3, "conversation_count": 1}
mock({"tweet-result?id=20": tweet})
r = w.read_url("https://x.com/jack/status/20")
ok(r["method"] == "x-syndication" and "https://example.com/x" in r["body"] and "t.co" not in r["body"], "x: t.co expanded, handler used")
ok(w._base36(1.5).startswith("1.i"), "x: base36 token math (1.5 -> 1.i...)")
w.http_get = real

# Handler miss falls through to HTTP and keeps note
def fake_fail(url, headers=None, timeout=20, _retry=True):
    return w.Fetched(url, 403, url, "<html><body><h1>Access denied</h1></body></html>", "text/html")
w.http_get = fake_fail
r = w.read_url("https://x.com/jack/status/20")
ok(r["verdict"] == "failed" and r["words"] < 60, "x: API miss + HTTP 403 -> failed, only short error text kept")
w.http_get = real

# assess() edge cases (never ok on walls / nothing)
mk = lambda md, wall="", **k: dict(md=md, wall=wall, sd=k.get("sd", {}), raw_words=k.get("raw_words", 999))
long = "word " * 500
ok(w.assess(mk(long), 200)[0] == "ok", "assess: long clean page ok")
ok(w.assess(mk(long), 404)[0] == "failed", "assess: 404 never ok even with long body")
ok(w.assess(mk(long), 403)[0] == "partial", "assess: 403 with large body capped at partial")
ok(w.assess(mk("word " * 60, "Sign in to view"), 200)[0] == "partial", "assess: teaser + wall -> partial")
ok(w.assess(mk("word " * 10, "captcha"), 200)[0] == "failed", "assess: tiny + wall -> failed")
ok(w.assess(mk(""), 200)[0] == "failed", "assess: empty -> failed")

# overlay pruning leaves article intact, even when body has class 'modal-open'
t = w.parse('<html><body class="modal-open"><div class="modal">Sign in</div><article>' + "<p>" + "Real text, with commas, and length. " * 20 + "</p></article></body></html>")
rem = w.prune(t.root); md = w.to_md(w.pick_main(t.root))
ok(len(rem) == 1 and "Real text" in md and "Sign in" not in md, "prune: removes modal, keeps article under body.modal-open")
print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED'}"); sys.exit(1 if fails else 0)
