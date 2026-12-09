#!/usr/bin/env python3
"""Offline tests for scripts/sources.py: mocked public APIs; checks content, completeness flags and honest partial/failed."""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")); import webread as w
F = w.Fetched
routes = {}
real = w.http_get
w.http_get = lambda url, headers=None, **k: next((v(url) if callable(v) else v for p, v in routes.items() if p in url), F(url, 404, body=""))
J = lambda o: F("", 200, body=json.dumps(o), ctype="application/json")
ok = True
def check(name, c, extra=""):
    global ok; ok &= bool(c); print(("pass  " if c else "FAIL  ") + name + ("  " + extra if not c else ""))

# Stack Exchange: 3 of 5 answers returned, has_more false -> PARTIAL with INCOMPLETE
routes.clear()
routes["/questions/1?"] = J({"items": [{"title": "How &amp; why?", "body": "<p>Question body text here with enough words to be real.</p>", "score": 5, "answer_count": 5, "tags": ["x"], "owner": {"display_name": "Q"}, "creation_date": 1200000000}]})
routes["/questions/1/answers"] = J({"items": [{"body": f"<p>Answer {i} text.</p>", "score": i, "is_accepted": i == 0, "owner": {"display_name": "A"}} for i in range(3)], "has_more": False})
r = w.read_url("https://stackoverflow.com/questions/1/x"); check("stackexchange partial when answers missing", r["verdict"] == "partial" and "INCOMPLETE" in " ".join(r["reasons"]) and "How & why?" in r["body"], str(r["verdict"]))
routes["/questions/1/answers"] = J({"items": [{"body": f"<p>Answer {i} text.</p>", "score": i, "owner": {"display_name": "A"}} for i in range(5)], "has_more": False})
r = w.read_url("https://stackoverflow.com/questions/1/x"); check("stackexchange ok when all answers present", r["verdict"] == "ok" and "Answer 4" in r["body"], r["verdict"])

# GitHub issue: 2 of 3 comments -> PARTIAL; all -> OK
routes.clear()
routes["/issues/7/comments"] = J([{"user": {"login": "a"}, "created_at": "t", "body": "first comment"}, {"user": {"login": "b"}, "created_at": "t", "body": "second comment"}])
routes["/issues/7"] = J({"title": "Bug", "state": "open", "user": {"login": "u"}, "created_at": "2020", "labels": [], "body": "It breaks.", "comments": 3})
r = w.read_url("https://github.com/o/r/issues/7"); check("github issue partial when comments missing", r["verdict"] == "partial", r["verdict"])
routes["/issues/7"] = J({"title": "Bug", "state": "open", "user": {"login": "u"}, "created_at": "2020", "labels": [], "body": "It breaks.", "comments": 2})
r = w.read_url("https://github.com/o/r/issues/7"); check("github issue ok with all comments", r["verdict"] == "ok" and "second comment" in r["body"], r["verdict"])

# GitHub blob -> raw file (checks the raw URL is built from branch + path)
routes.clear(); routes["raw.githubusercontent.com/o/r/main/docs/guide.md"] = F("", 200, body="# Guide\n\nReal file content with enough words to count.", ctype="text/plain")
r = w.read_url("https://github.com/o/r/blob/main/docs/guide.md"); check("github blob uses raw url", r["method"] == "github-raw" and "Real file content" in r["body"], r["method"])

# Bluesky thread with a reply
routes.clear()
routes["resolveHandle"] = J({"did": "did:plc:x"})
post = lambda h, t: {"post": {"author": {"handle": h, "displayName": h}, "record": {"text": t, "createdAt": "2024"}, "likeCount": 1, "repostCount": 0, "replyCount": 1}}
routes["getPostThread"] = J({"thread": dict(post("a.bsky", "root post text"), replies=[post("b.bsky", "a reply here")])})
r = w.read_url("https://bsky.app/profile/a.bsky/post/abc"); check("bluesky post + reply", r["verdict"] == "ok" and "a reply here" in r["body"] and "root post text" in r["body"], r["verdict"])

# Google Docs not public -> FAILED login, never content
routes.clear(); routes["/export"] = F("https://accounts.google.com/x", 200, final="https://accounts.google.com/x", body="<html>sign in</html>", ctype="text/html")
r = w.read_url("https://docs.google.com/document/d/abc123/edit"); check("gdoc private -> failed/login", r["verdict"] == "failed" and r.get("gate") == "login", f"{r['verdict']} {r.get('gate')}")
routes["/export"] = F("", 200, body="Plain exported document text with several words in it.", ctype="text/plain")
r = w.read_url("https://docs.google.com/document/d/abc123/edit"); check("gdoc public -> ok", r["verdict"] == "ok" and "exported document" in r["body"], r["verdict"])

# YouTube without captions -> PARTIAL, says transcript missing (never invents the spoken content)
routes.clear()
pr = {"videoDetails": {"title": "T", "author": "C", "lengthSeconds": "65", "viewCount": "9", "shortDescription": "desc text"}}
routes["watch?v="] = F("", 200, body="<script>var ytInitialPlayerResponse = " + json.dumps(pr) + ";var x</script>", ctype="text/html")
r = w.read_url("https://youtu.be/abcdefghijk"); check("youtube no captions -> partial", r["verdict"] == "partial" and "transcript" in " ".join(r["reasons"]), r["verdict"])
print("ALL PASS" if ok else "FAILURES"); sys.exit(0 if ok else 1)
