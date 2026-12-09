"""Source-specific readers for web-reader (stdlib only). Each uses the site's own PUBLIC API or export endpoint, the
same data any anonymous visitor can get, and returns a result built with webread._result so verdict/gate rules stay uniform.

Handlers are registered by webread.py:  
# ---------------------------------------------------------------- Discourse forums (any host: /t/slug/123 serves public JSON)
def discourse(url):
    p = urlparse(url); m = re.match(r"/t/(?:[^/]+/)?(\d+)(?:/(\d+))?/?$", p.path)
    if not m: return None
    base = f"{p.scheme}://{p.netloc}"; tid = m.group(1)
    d = _json(f"{base}/t/{tid}.json")
    if not d or "post_stream" not in d: return None
    posts = list(d["post_stream"].get("posts", [])); ids = d["post_stream"].get("stream", [])
    have = {x["id"] for x in posts}; need = [i for i in ids if i not in have][:300]
    for k in range(0, len(need), 20):
        q = "&".join(f"post_ids[]={i}" for i in need[k:k+20])
        e = _json(f"{base}/t/{tid}/posts.json?{q}")
        if e: posts += e.get("post_stream", {}).get("posts", [])
    posts.sort(key=lambda x: x.get("post_number", 0))
    md = [f"# {d.get('title','')}", f"*{d.get('posts_count', len(posts))} posts · category {d.get('category_id')} · {d.get('created_at','')}*", ""]
    for x in posts:
        md += [f"### #{x.get('post_number')} {x.get('name') or x.get('username')} (@{x.get('username')}) · {x.get('created_at','')}", "", _html_to_md(x.get("cooked", "")), ""]
    total = d.get("posts_count", len(ids)); got = len(posts)
    notes = [f"Discourse public JSON: {got} of {total} posts"]
    if got < total: notes.append(f"INCOMPLETE: only {got} of {total} posts were retrieved (long thread; ask for a specific range)")
    return _res(url, "discourse-json", "\n".join(md), notes, "ok" if got >= total else "partial", title=d.get("title", ""), author=(posts[0].get("username") if posts else ""), date=d.get("created_at", ""))

URL_HANDLERS = [
    (re.compile(r"https?://[^/]+/t/(?:[^/]+/)?\d+(?:/\d+)?/?$", re.I), discourse),(regex, fn)], and pdf_result(url) for application/pdf responses.
Every handler returns None when it does not apply or cannot help (the pipeline then falls back to plain HTTP/HTML).
"""
import json, os, re, shutil, subprocess, sys, tempfile, urllib.request, urllib.error
from urllib.parse import urlparse, parse_qs, quote, unquote

W = None   # the webread module, injected by webread.py (avoids a circular import)


def _json(url, headers=None):
    f = W.http_get(url, dict({"Accept": "application/json"}, **(headers or {})))
    if f.status != 200 or f.err: return None
    try: return json.loads(f.body)
    except Exception: return None


def _html_to_md(h):
    ex = W.extract_html("<html><body><article>" + h + "</article></body></html>", "http://x/")
    return ex.get("md", "") if ex else ""


def _res(url, method, md, notes=(), verdict="ok", **kw):
    return {"_built": W._result(url, method, 200, verdict, md, list(notes), **kw)}



# ---------------------------------------------------------------- OCR (macOS Vision via a tiny Swift helper, compiled once and cached)
def ocr_file(path):
    """Text from an image or scanned PDF, or None when OCR is unavailable (non-macOS / no Swift toolchain)."""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocr.swift")
    if sys.platform != "darwin" or not shutil.which("swiftc") or not os.path.exists(src): return None
    exe = os.path.join(tempfile.gettempdir(), "web-reader-cache", "ocr-bin")
    os.makedirs(os.path.dirname(exe), mode=0o700, exist_ok=True)
    if not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src):
        r = subprocess.run(["swiftc", "-O", src, "-o", exe], capture_output=True, text=True, timeout=600)
        if r.returncode != 0: return None
    r = subprocess.run([exe, path], capture_output=True, text=True, timeout=600)
    return r.stdout if r.returncode == 0 else None


def image_result(url):
    try: raw, final, big = _fetch_bytes(url, 25_000_000)
    except Exception as e: return _res(url, "ocr", "", [f"download failed: {type(e).__name__}: {e}"], "failed")
    ext = (re.search(r"\.(png|jpe?g|gif|webp|tiff?|bmp|heic)(?:$|\?)", final, re.I) or [None, "png"])[1]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "img." + ext); open(path, "wb").write(raw)
        text = ocr_file(path)
    if text is None:
        return _res(final, "ocr", "", ["image: no OCR available here (needs macOS with Swift). The user can paste/save the image so Claude can view it"], "failed", gate="unsupported")
    if W.words(text) < 2:
        return _res(final, "ocr", "", ["image contains no readable text (it may be a photo/graphic: the user can paste it so Claude can look at it)"], "failed", gate="unsupported")
    few = W.words(text) < 8
    return _res(final, "ocr", text.strip(), ["text recognised from the image by OCR (macOS Vision): may contain recognition errors; pictures/graphics are not described"] + (["INCOMPLETE: only a few words recognised; this is mostly a picture. The user can paste the image so Claude can look at it"] if few else []), "partial" if few else "ok")

# ---------------------------------------------------------------- PDF
def _pdf_text(path):
    """(text, pages, tool). Prefers pdftotext (poppler); else pypdf via `uv run --with pypdf` (downloads once, cached)."""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"], capture_output=True, text=True, timeout=120)
        if r.returncode == 0: return r.stdout, r.stdout.count("\f") + 1, "pdftotext"
    if shutil.which("uv"):
        code = ("import sys,pypdf;r=pypdf.PdfReader(sys.argv[1]);"
                "m=r.metadata;print('\\x01'+((m.title if m and m.title else '') or ''));"
                "print('\\f'.join((p.extract_text() or '') for p in r.pages))")
        r = subprocess.run(["uv", "run", "--no-project", "--quiet", "--with", "pypdf", "python", "-c", code, path],
                           capture_output=True, text=True, timeout=240)
        if r.returncode == 0 and r.stdout.strip(): return r.stdout, r.stdout.count("\f") + 1, "pypdf"
    try:
        import pypdf
        rd = pypdf.PdfReader(path); t = "\f".join((p.extract_text() or "") for p in rd.pages)
        return t, len(rd.pages), "pypdf"
    except Exception: pass
    return None, 0, ""


def pdf_result(url):
    if urlparse(url).scheme not in ("http", "https"): return _res(url, "pdf", "", ["only http/https URLs are read"], "failed")
    req = urllib.request.Request(W.normalize_url(url), headers={"User-Agent": W.UA, "Accept": "application/pdf,*/*"})
    try:
        r = urllib.request.urlopen(req, timeout=60); raw = r.read(60_000_001); final = r.geturl()
    except Exception as e:
        return _res(url, "pdf", "", [f"PDF download failed: {type(e).__name__}: {e}"], "failed")
    if len(raw) > 60_000_000:
        return _res(final, "pdf", "", ["PDF larger than 60 MB: not read"], "failed")
    if not raw.startswith(b"%PDF"):
        return _res(final, "pdf", "", ["server said PDF but sent something else (login page or error?)"], "failed", gate="login")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "doc.pdf"); open(path, "wb").write(raw)
        text, pages, tool = _pdf_text(path)
    if text is None:
        return _res(final, "pdf", "", ["no PDF text extractor available: install poppler (`brew install poppler`) or uv (pypdf is fetched on demand); or open the PDF in Chrome and use get_page_text"], "failed")
    meta_title = ""
    if text.startswith("\x01"): meta_title, _, text = text[1:].partition("\n")
    pgs = [p for p in text.split("\f")]
    n = W.words(text)
    empty = sum(1 for p in pgs if W.words(p) < 5)
    if n < 30 * max(1, pages) * 0.2 or n < 40:
        with tempfile.TemporaryDirectory() as d2:
            p2 = os.path.join(d2, "scan.pdf"); open(p2, "wb").write(raw)
            ocr = ocr_file(p2) if pages <= 60 else None
        if ocr and W.words(ocr) >= 5:
            opgs = [re.sub(r"\n(?!\n)", " ", x).strip() for x in ocr.split("\f")]
            return _res(final, "pdf-ocr", "\n\n".join(x for x in opgs if x), [f"scanned PDF ({pages} pages, no text layer): text recognised by OCR (macOS Vision), may contain recognition errors"], title=meta_title.strip())
        return _res(final, "pdf", "", [f"PDF has {pages} page(s) but almost no text layer ({n} words) and OCR was unavailable or found no text (OCR needs macOS with Swift): it is probably scanned images"], "failed")
    # light cleanup: de-hyphenate line breaks, join wrapped lines inside paragraphs, mark page breaks
    out = []
    for i, p in enumerate(pgs, 1):
        p = re.sub(r"(\w)-\n(\w)", r"\1\2", p)
        p = re.sub(r"[ \t]+\n", "\n", p)
        p = re.sub(r"(?<![.:!?\n])\n(?!\n)", " ", p)
        p = re.sub(r"[ ]{2,}", " ", p).strip()
        if p: out.append(p)
    md = "\n\n".join(out)
    notes = [f"{pages} pages, {n} words via {tool}; layout (columns, tables, figures) is flattened"]
    verdict = "ok"
    if empty >= max(2, pages // 4):
        verdict = "partial"; notes.append(f"INCOMPLETE: {empty} of {pages} pages have no text layer (scanned or image-only pages were skipped)")
    title = meta_title.strip()
    return _res(final, "pdf", md, notes, verdict, title=title)



# ---------------------------------------------------------------- Office files (docx / pptx / xlsx are zips of XML)
def _fetch_bytes(url, limit=60_000_000):
    if urlparse(url).scheme not in ("http", "https"): raise ValueError("only http/https URLs are read")
    req = urllib.request.Request(W.normalize_url(url), headers={"User-Agent": W.UA})
    r = urllib.request.urlopen(req, timeout=60); raw = r.read(limit + 1)
    return raw[:limit], r.geturl(), len(raw) > limit

def office_result(url, kind):
    import zipfile, io, html as _h
    try: raw, final, big = _fetch_bytes(url)
    except Exception as e: return _res(url, "office", "", [f"download failed: {type(e).__name__}: {e}"], "failed")
    if big: return _res(final, "office", "", ["file larger than 60 MB: not read"], "failed")
    try: z = zipfile.ZipFile(io.BytesIO(raw))
    except Exception: return _res(final, "office", "", ["not a valid Office file (login page or error?)"], "failed", gate="login")
    def txt(x): return _h.unescape(re.sub(r"<[^>]+>", "", x))
    out = []
    if kind == "docx":
        xml = z.read("word/document.xml").decode("utf8", "replace")
        for para in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
            t = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, re.S)); t = txt(t).strip()
            if not t: continue
            m = re.search(r'<w:pStyle w:val="Heading(\d)"', para)
            out.append(("#" * int(m.group(1)) + " " + t) if m else t)
    elif kind == "pptx":
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.search(r"(\d+)", n.split("/")[-1]).group(1)))
        for i, n in enumerate(slides, 1):
            xml = z.read(n).decode("utf8", "replace")
            paras = [txt("".join(re.findall(r"<a:t>(.*?)</a:t>", pp, re.S))).strip() for pp in re.findall(r"<a:p>.*?</a:p>", xml, re.S)]
            out.append(f"## Slide {i}\n\n" + "\n".join(x for x in paras if x))
            nn = f"ppt/notesSlides/notesSlide{i}.xml"
            if nn in z.namelist():
                nt = txt(" ".join(re.findall(r"<a:t>(.*?)</a:t>", z.read(nn).decode("utf8", "replace"), re.S))).strip()
                if nt: out.append(f"*Notes:* {nt}")
    else:  # xlsx
        ss = []
        if "xl/sharedStrings.xml" in z.namelist():
            ss = [txt("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S))) for si in re.findall(r"<si>.*?</si>", z.read("xl/sharedStrings.xml").decode("utf8", "replace"), re.S)]
        names = re.findall(r'<sheet [^>]*name="([^"]+)"', z.read("xl/workbook.xml").decode("utf8", "replace"))
        for i, sn in enumerate(sorted((n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), key=lambda n: int(re.search(r"(\d+)", n.split("/")[-1]).group(1))), 0):
            rows = []
            for row in re.findall(r"<row[^>]*>(.*?)</row>", z.read(sn).decode("utf8", "replace"), re.S):
                cells = []
                for c in re.findall(r"<c([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
                    attrs, inner = c; v = re.search(r"<v>(.*?)</v>", inner or "", re.S)
                    val = (v.group(1) if v else "")
                    if 't="s"' in attrs and val.isdigit() and int(val) < len(ss): val = ss[int(val)]
                    elif 't="inlineStr"' in attrs: val = txt(inner)
                    cells.append(_h.unescape(val).replace("|", "/"))
                if any(cells): rows.append("| " + " | ".join(cells) + " |")
            out.append(f"## Sheet: {names[i] if i < len(names) else i+1}\n\n" + "\n".join(rows))
    md = "\n\n".join(out)
    if W.words(md) < 3: return _res(final, "office", "", ["no text found in the file"], "failed")
    return _res(final, "office-" + kind, md, [f"{kind} text extracted from the file's XML (formatting, images and charts are not included)"])

# ---------------------------------------------------------------- YouTube
def youtube(url):
    p = urlparse(url); q = parse_qs(p.query)
    vid = (q.get("v") or [None])[0]
    if not vid:
        m = re.match(r"/(?:shorts|embed|live|v)/([\w-]{11})", p.path) or (re.match(r"/([\w-]{11})$", p.path) if p.netloc.endswith("youtu.be") else None)
        vid = m.group(1) if m else None
    if not vid: return None
    f = W.http_get(f"https://www.youtube.com/watch?v={vid}", {"Accept-Language": "en-US,en;q=0.9"})
    m = re.search(r"ytInitialPlayerResponse\s*=\s*(\{.+?\});(?:var|</script>)", f.body, re.S)
    if not m: return None
    try: pr = json.loads(m.group(1))
    except Exception: return None
    vd = pr.get("videoDetails", {})
    if not vd.get("title"): return None
    secs = int(vd.get("lengthSeconds") or 0)
    head = [f"# {vd['title']}", f"**Channel:** {vd.get('author','')} · **Length:** {secs//60}:{secs%60:02d} · **Views:** {vd.get('viewCount','?')}", ""]
    desc = (vd.get("shortDescription") or "").strip()
    if desc: head += ["## Description", desc, ""]
    tracks = ((pr.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
    transcript = ""; lang = ""
    if tracks:
        tr = next((t for t in tracks if t.get("languageCode", "").startswith("en") and t.get("kind") != "asr"), None) \
            or next((t for t in tracks if t.get("languageCode", "").startswith("en")), None) or tracks[0]
        g = W.http_get(tr["baseUrl"] + "&fmt=json3")
        try:
            ev = json.loads(g.body).get("events", [])
            lines = []
            for e in ev:
                segs = "".join(s.get("utf8", "") for s in e.get("segs", []) or []).replace("\n", " ").strip()
                if segs: lines.append((e.get("tStartMs", 0) // 1000, segs))
            if lines:
                lang = tr.get("name", {}).get("simpleText", tr.get("languageCode", ""))
                out = []; bucket = []; t0 = lines[0][0]
                for t, s in lines:                       # one paragraph per ~30 s with a timestamp
                    if t - t0 >= 30 and bucket: out.append(f"[{t0//60}:{t0%60:02d}] " + " ".join(bucket)); bucket = []; t0 = t
                    bucket.append(s)
                if bucket: out.append(f"[{t0//60}:{t0%60:02d}] " + " ".join(bucket))
                transcript = "\n\n".join(out)
        except Exception: pass
    if transcript:
        md = "\n".join(head) + f"## Transcript ({lang}{', auto-generated' if tr.get('kind')=='asr' else ''})\n\n" + transcript
        return _res(url, "youtube", md, ["transcript from the video's public caption track (not the audio)"], title=vd["title"], author=vd.get("author", ""))
    md = "\n".join(head)
    return _res(url, "youtube", md, ["INCOMPLETE: the spoken transcript is not available over HTTP (YouTube only serves it to the real browser). Open the video in the user's Chrome and read the transcript panel: see references/sites.md 'YouTube transcript'"], "partial", title=vd["title"], author=vd.get("author", ""), gate="")


# ---------------------------------------------------------------- Stack Exchange
SE_SITES = {"stackoverflow.com": "stackoverflow", "superuser.com": "superuser", "serverfault.com": "serverfault", "askubuntu.com": "askubuntu",
            "mathoverflow.net": "mathoverflow.net"}

def stackexchange(url):
    p = urlparse(url); h = re.sub(r"^www\.", "", p.netloc.lower())
    site = SE_SITES.get(h) or (h.replace(".stackexchange.com", "") if h.endswith(".stackexchange.com") else None)
    m = re.match(r"/(?:questions|q|a)/(\d+)", p.path)
    if not site or not m: return None
    qid = m.group(1)
    f = W.http_get(f"https://api.stackexchange.com/2.3/questions/{qid}?site={site}&filter=withbody", {"Accept": "application/json"})
    try: q = json.loads(f.body)["items"][0]
    except Exception: return None
    ans, more = [], False
    for page in range(1, 6):
        a = W.http_get(f"https://api.stackexchange.com/2.3/questions/{qid}/answers?site={site}&filter=withbody&sort=votes&pagesize=50&page={page}", {"Accept": "application/json"})
        try: d = json.loads(a.body)
        except Exception: break
        ans += d.get("items", []); more = d.get("has_more", False)
        if not more: break
    import html as _h
    q["title"] = _h.unescape(q["title"])
    md = [f"# {q['title']}",
          f"*Asked by {q['owner'].get('display_name','?')} · score {q['score']} · {q.get('answer_count',0)} answers · tags: {', '.join(q.get('tags', []))}*", "", _html_to_md(q["body"]), ""]
    for i, x in enumerate(ans, 1):
        tag = " ✔ accepted" if x.get("is_accepted") else ""
        md += [f"## Answer {i} (score {x['score']}{tag}) by {x['owner'].get('display_name','?')}", "", _html_to_md(x["body"]), ""]
    cm = W.http_get(f"https://api.stackexchange.com/2.3/posts/{qid};{';'.join(str(x['answer_id']) for x in ans[:20] if x.get('answer_id'))}/comments?site={site}&filter=withbody&pagesize=100", {"Accept": "application/json"}) if any(x.get('answer_id') for x in ans) else None
    try: cmts = json.loads(cm.body).get("items", []) if cm else []
    except Exception: cmts = []
    if cmts:
        md += ["## Comments", ""] + [f"- **{c['owner'].get('display_name','?')}** (on {'question' if str(c['post_id']) == qid else 'answer ' + str(c['post_id'])}): {_html_to_md(c['body']).strip()}" for c in cmts]
    notes = [f"Stack Exchange API: question + {len(ans)} of {q.get('answer_count', len(ans))} answers + {len(cmts)} comments (comments on the top 20 answers)"]
    verdict = "partial" if more or len(ans) < q.get("answer_count", 0) else "ok"
    if verdict == "partial": notes.append("INCOMPLETE: not all answers were returned")
    return _res(url, "stackexchange-api", "\n".join(md), notes, verdict, title=q["title"], author=q["owner"].get("display_name", ""),
                date=__import__("datetime").datetime.utcfromtimestamp(q["creation_date"]).strftime("%Y-%m-%d"))


# ---------------------------------------------------------------- GitHub
def github(url):
    p = urlparse(url); parts = [x for x in p.path.split("/") if x]
    if p.netloc.lower() == "gist.github.com":
        gid = parts[-1] if parts else ""
        d = _json(f"https://api.github.com/gists/{gid}")
        if not d: return None
        md = [f"# Gist by {d.get('owner',{}).get('login','?')}: {d.get('description') or ''}".strip()]
        for fn, fi in d.get("files", {}).items():
            body = fi.get("content", "")
            md += ["", f"## {fn}", "```", body, "```"] if not fn.endswith(".md") else ["", f"## {fn}", "", body]
        trunc = any(fi.get("truncated") for fi in d.get("files", {}).values())
        return _res(url, "github-api", "\n".join(md), [("INCOMPLETE: a file was truncated by GitHub" if trunc else "")], "partial" if trunc else "ok", author=d.get("owner", {}).get("login", ""))
    if len(parts) < 2: return None
    o, r = parts[0], re.sub(r"\.git$", "", parts[1])
    if len(parts) >= 4 and parts[2] in ("issues", "pull") and parts[3].isdigit():
        n = parts[3]; kind = "issues"
        it = _json(f"https://api.github.com/repos/{o}/{r}/issues/{n}")
        if not it: return None
        cs = []; page = 1
        while page <= 5:
            c = _json(f"https://api.github.com/repos/{o}/{r}/issues/{n}/comments?per_page=100&page={page}") or []
            cs += c
            if len(c) < 100: break
            page += 1
        md = [f"# {it['title']}  ({'PR' if 'pull_request' in it else 'issue'} #{n}, {it['state']})",
              f"*{it['user']['login']} · {it['created_at']} · labels: {', '.join(l['name'] for l in it.get('labels', [])) or 'none'}*", "", it.get("body") or "_(no description)_", ""]
        for c in cs: md += [f"### {c['user']['login']} · {c['created_at']}", "", c.get("body") or "", ""]
        if "pull_request" in it:
            fl = _json(f"https://api.github.com/repos/{o}/{r}/pulls/{n}/files?per_page=100") or []
            if fl:
                md += ["## Files changed", ""] + [f"- `{x['filename']}` (+{x['additions']} −{x['deletions']})" for x in fl]
                diff = W.http_get(f"https://patch-diff.githubusercontent.com/raw/{o}/{r}/pull/{n}.diff") if False else W.http_get(f"https://github.com/{o}/{r}/pull/{n}.diff")
                if diff.status == 200 and diff.body.strip():
                    cap = 60000; body_ = diff.body[:cap]
                    md += ["", "## Diff", "```diff", body_, "```"] + ([f"*(diff truncated at {cap} chars of {len(diff.body)})*"] if len(diff.body) > cap else [])
            rc = _json(f"https://api.github.com/repos/{o}/{r}/pulls/{n}/comments?per_page=100") or []
            if rc:
                md += ["", "## Review comments", ""]
                for c in rc: md += [f"- **{c['user']['login']}** on `{c.get('path','')}`: {(c.get('body') or '').strip()}"]
        full = len(cs) >= it.get("comments", 0)
        notes = [f"GitHub API: description + {len(cs)} of {it.get('comments', 0)} comments" + ("; plus files, diff (first 60k chars) and inline review comments" if 'pull_request' in it else "")]
        if not full: notes.append("INCOMPLETE: not all comments were returned")
        return _res(url, "github-api", "\n".join(md), notes, "ok" if full else "partial", title=it["title"], author=it["user"]["login"], date=it["created_at"])
    if len(parts) >= 5 and parts[2] == "blob":
        raw = f"https://raw.githubusercontent.com/{o}/{r}/{parts[3]}/{'/'.join(parts[4:])}"
        f = W.http_get(raw)
        if f.status != 200: return None
        ext = parts[-1].rsplit(".", 1)[-1] if "." in parts[-1] else ""
        body = f.body if ext.lower() in ("md", "markdown", "txt", "rst") else f"```{ext}\n{f.body}\n```"
        return _res(url, "github-raw", f"# {parts[-1]} ({o}/{r})\n\n" + body, [f"INCOMPLETE: {f.cut}"] if f.cut else [], "partial" if f.cut else "ok", title=parts[-1])
    if len(parts) == 2 or (len(parts) >= 4 and parts[2] == "tree"):
        meta = _json(f"https://api.github.com/repos/{o}/{r}")
        if not meta: return None
        rd = W.http_get(f"https://api.github.com/repos/{o}/{r}/readme", {"Accept": "application/vnd.github.raw"})
        md = [f"# {o}/{r}", f"**{meta.get('description') or ''}**", f"*{meta.get('stargazers_count',0)} stars · {meta.get('forks_count',0)} forks · language: {meta.get('language')} · license: {(meta.get('license') or {}).get('spdx_id')} · updated {meta.get('pushed_at')}*", ""]
        if rd.status == 200 and rd.body.strip(): md += ["## README", "", rd.body]
        else: md += ["_(repository has no README)_"]
        return _res(url, "github-api", "\n".join(md), ["repo metadata + README (source files are not read; ask for a specific file URL)"], title=f"{o}/{r}", author=o, date=meta.get("pushed_at", ""))
    return None


# ---------------------------------------------------------------- Bluesky / Mastodon
def bluesky(url):
    m = re.match(r"https?://bsky\.app/profile/([^/]+)/post/([\w]+)", url)
    if not m: return None
    handle, rkey = m.groups()
    did = handle if handle.startswith("did:") else (_json(f"https://public.api.bsky.app/xrpc/com.atproto.identity.resolveHandle?handle={handle}") or {}).get("did")
    if not did: return None
    t = _json(f"https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?uri={quote(f'at://{did}/app.bsky.feed.post/{rkey}')}&depth=10&parentHeight=0")
    if not t or "thread" not in t or "post" not in t["thread"]: return None
    def fmt(node, depth=0):
        p = node["post"]; a = p["author"]; rec = p["record"]
        s = [f"{'> ' * depth}**{a.get('displayName') or a['handle']}** (@{a['handle']}) · {rec.get('createdAt','')}", f"{'> ' * depth}{rec.get('text','')}"]
        emb = p.get("embed") or {}
        for img in emb.get("images", []) or []: s.append(f"{'> ' * depth}[image: {img.get('alt','')}]({img.get('fullsize','')})")
        s.append(f"{'> ' * depth}*{p.get('likeCount',0)} likes · {p.get('repostCount',0)} reposts · {p.get('replyCount',0)} replies*")
        out = ["\n".join(s)]
        for r in node.get("replies", []) or []:
            if "post" in r: out += fmt(r, depth + 1)
        return out
    root = t["thread"]; md = "\n\n".join(fmt(root))
    a = root["post"]["author"]
    return _res(url, "bluesky-api", md, [], title=f"Post by @{a['handle']}", author=a.get("displayName", ""), date=root["post"]["record"].get("createdAt", ""))


def mastodon(url):
    p = urlparse(url); m = re.match(r"/@([^/]+)/(\d{6,})$", p.path) or re.match(r"/users/([^/]+)/statuses/(\d+)$", p.path)
    if not m: return None
    base = f"{p.scheme}://{p.netloc}"
    st = _json(f"{base}/api/v1/statuses/{m.group(2)}")
    if not st or "content" not in st: return None
    ctx = _json(f"{base}/api/v1/statuses/{m.group(2)}/context") or {}
    def one(s, depth=0):
        a = s["account"]; txt = _html_to_md(s["content"]) or re.sub(r"<[^>]+>", "", s["content"])
        pre = "> " * depth
        lines = [f"{pre}**{a.get('display_name') or a['acct']}** (@{a['acct']}) · {s.get('created_at','')}", pre + txt.replace("\n", "\n" + pre)]
        for ma in s.get("media_attachments", []): lines.append(f"{pre}[{ma.get('type')}: {ma.get('description') or ''}]({ma.get('url')})")
        lines.append(f"{pre}*{s.get('favourites_count',0)} favourites · {s.get('reblogs_count',0)} boosts · {s.get('replies_count',0)} replies*")
        return "\n".join(lines)
    md = [one(st)] + [one(d, 1) for d in ctx.get("descendants", [])[:60]]
    return _res(url, "mastodon-api", "\n\n".join(md), [], title=f"Post by @{st['account']['acct']}", author=st["account"].get("display_name", ""), date=st.get("created_at", ""))


# ---------------------------------------------------------------- Google Docs / Sheets / Slides (only when link-shared publicly)
def gdocs(url):
    m = re.match(r"https?://docs\.google\.com/(document|spreadsheets|presentation)/d/([\w-]+)", url)
    if not m: return None
    kind, did = m.groups()
    ex = {"document": "export?format=txt", "spreadsheets": "export?format=csv", "presentation": "export/txt"}[kind]
    if kind == "spreadsheets":
        g = re.search(r"[#&?]gid=(\d+)", url)
        if g: ex += f"&gid={g.group(1)}"
    f = W.http_get(f"https://docs.google.com/{kind}/d/{did}/{ex}")
    if f.status != 200 or "accounts.google.com" in f.final or "text/html" in f.ctype.lower():
        return _res(url, "gdocs-export", "", ["this Google file is not shared publicly (anyone-with-link): it needs the user's logged-in Chrome, or the user can share/paste it"], "failed", gate="login")
    body = f.body.lstrip("﻿")
    if kind == "spreadsheets": body = "```csv\n" + body + "\n```"
    return _res(url, "gdocs-export", body, [f"INCOMPLETE: {f.cut}"] if f.cut else [], "partial" if f.cut else "ok")


URL_HANDLERS = [
    (re.compile(r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/", re.I), youtube),
    (re.compile(r"https?://(?:www\.)?(?:stackoverflow\.com|superuser\.com|serverfault\.com|askubuntu\.com|mathoverflow\.net|[\w-]+\.stackexchange\.com)/(?:questions|q|a)/\d+", re.I), stackexchange),
    (re.compile(r"https?://(?:www\.)?github\.com/[^/]+/[^/]+", re.I), github),
    (re.compile(r"https?://gist\.github\.com/", re.I), github),
    (re.compile(r"https?://bsky\.app/profile/", re.I), bluesky),
    (re.compile(r"https?://docs\.google\.com/(?:document|spreadsheets|presentation)/d/", re.I), gdocs),
    (re.compile(r"https?://[^/]+/(?:@[^/]+/\d{6,}|users/[^/]+/statuses/\d+)$", re.I), mastodon),
]
