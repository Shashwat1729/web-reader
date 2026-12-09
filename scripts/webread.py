#!/usr/bin/env python3
"""web-reader: fetch a URL (or read saved HTML) and emit clean Markdown plus an honest status.

Stdlib only (Python 3.8+). Tiers: site API handlers -> plain HTTP + HTML parsing
(+JSON-LD/OpenGraph); `--only headless` (opt-in, unauthenticated Chrome --dump-dom; hangs on some Brave installs).
The browser-session tier (logged-in Chrome) is driven by Claude; see SKILL.md.

Exit codes: 0 ok, 2 partial (content incomplete/walled), 3 failed (nothing usable).
"""
import argparse, gzip, hashlib, html, json, os, re, shutil, subprocess, sys, tempfile, time, zlib
import urllib.request, urllib.error
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

MAX_BYTES = 40_000_000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP = {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "head", "object", "button",
        "select", "textarea", "input", "dialog"}
NOISE = {"nav", "footer", "aside", "header"}
BLOCK = {"p", "div", "section", "article", "main", "ul", "ol", "li", "table", "tr", "blockquote", "pre",
         "h1", "h2", "h3", "h4", "h5", "h6", "figure", "figcaption", "dl", "dt", "dd", "details", "summary", "hr", "br"}
OVERLAY_RE = re.compile(r"(^|[-_ ])(cookie|cookies|consent|gdpr|onetrust|cmp|modal|overlay|popup|pop-up|paywall|"
                        r"newsletter|subscribe|subscription|signin|sign-in|signup|sign-up|login|authwall|"
                        r"join-wall|interstitial|backdrop|lightbox|adblock|toast|share-bar|sharebar|"
                        r"social-share|breadcrumbs?|skip-link|sidebar|related|recommend\w*|promo|advert\w*|"
                        r"ad-slot|sponsor\w*)($|[-_ ])", re.I)
WALL_RE = re.compile(r"(sign in to (view|continue|see|read)|join (linkedin )?to (view|see|read)|log ?in to (view|continue|see|read)|"
                     r"create (a free )?account to|verify (that )?you are (a )?human|just a moment|enable javascript|"
                     r"access denied|subscribe to (continue|read|unlock)|member-only story|already a member\?|"
                     r"this content is (only )?available to|you must (be )?(log|sign)ged? ?in|unusual traffic|captcha|"
                     r"are you a robot|to continue reading|please enable cookies)", re.I)
POST_TYPES = {"socialmediaposting", "discussionforumposting", "tweet", "comment", "question", "answer"}
ART_TYPES = {"article", "newsarticle", "blogposting", "techarticle", "report", "scholarlyarticle",
             "liveblogposting", "reportage", "analysisnewsarticle", "opinionnewsarticle", "review"}


class Node:
    __slots__ = ("tag", "attrs", "kids", "parent")
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.kids, self.parent = tag, dict(attrs or {}), [], parent
    def get(self, k, d=""):
        return self.attrs.get(k) or d


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root"); self.cur = self.root; self.meta = []; self.ld = []
        self.title = ""; self._in_title = False; self._in_ld = False; self._ldbuf = []
    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta": self.meta.append(a); return
        if tag == "title": self._in_title = True
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self._in_ld = True; self._ldbuf = []
        if tag in VOID:
            self.cur.kids.append(Node(tag, a, self.cur)); return
        n = Node(tag, a, self.cur); self.cur.kids.append(n); self.cur = n
    def handle_startendtag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta": self.meta.append(a)
        else: self.cur.kids.append(Node(tag, a, self.cur))
    def handle_endtag(self, tag):
        if tag == "title": self._in_title = False
        if tag == "script" and self._in_ld:
            self._in_ld = False; self.ld.append("".join(self._ldbuf))
        if tag in VOID: return
        n = self.cur
        while n is not None and n.tag != tag: n = n.parent
        if n is not None and n.parent is not None: self.cur = n.parent
    def handle_data(self, data):
        if self._in_title: self.title += data
        if self._in_ld: self._ldbuf.append(data); return
        self.cur.kids.append(data)


def parse(html_text):
    t = Tree()
    try: t.feed(html_text); t.close()
    except Exception: pass
    return t


def tokens(n):
    return " ".join([n.get("class"), n.get("id")]).lower()


def is_overlay(n):
    if n.tag in ("html", "body", "main", "article"): return False
    if n.get("role").lower() in ("dialog", "alertdialog") or n.get("aria-modal").lower() == "true": return True
    if n.get("hidden") != "" and "hidden" in n.attrs: return True
    # NB: aria-hidden is deliberately ignored: sites set it on the REAL content while a modal is open.
    return bool(OVERLAY_RE.search(tokens(n)))


def text_of(n, skip_noise=True):
    out = []
    def rec(x):
        if isinstance(x, str): out.append(x); return
        if x.tag in SKIP or (skip_noise and x.tag in NOISE): return
        for k in x.kids: rec(k)
        if x.tag in BLOCK: out.append("\n")
    rec(n)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def holds_main(n):
    for k in n.kids:
        if isinstance(k, str): continue
        if k.tag in ("article", "main") or k.get("role") == "main" or holds_main(k): return True
    return False


def prune(root):
    """Remove overlays/banners/noise in place. Returns list of removed-overlay snippets (for diagnostics)."""
    removed = []
    def rec(n):
        keep = []
        for k in n.kids:
            if isinstance(k, str): keep.append(k); continue
            if k.tag in SKIP: continue
            if is_overlay(k) and not holds_main(k):
                tl = text_of(k, False)
                # a huge block labelled "modal"/"paywall" is probably the real content wrapper: keep it
                if len(tl) < 2500:
                    if tl: removed.append(tl[:200])
                    continue
            rec(k); keep.append(k)
        n.kids = keep
    rec(root)
    return removed


def link_len(n):
    tot = 0
    def rec(x):
        nonlocal tot
        if isinstance(x, str): return
        if x.tag == "a": tot += len(text_of(x, False)); return
        for k in x.kids: rec(k)
    rec(n); return tot


def pick_main(root):
    """Choose the main content node: semantic tags first, readability-style paragraph scoring as fallback."""
    cands = []
    def walk(n):
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag in ("article", "main") or k.get("role") == "main" or k.get("itemprop") == "articleBody":
                cands.append(k)
            walk(k)
    walk(root)
    def score(n):
        t = len(text_of(n)); return t - 2 * link_len(n)
    best_sem = max(cands, key=score, default=None)
    # paragraph scoring
    scores = {}
    def walk2(n):
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag in ("p", "pre", "blockquote", "li") or (k.tag == "div" and not any(
                    not isinstance(c, str) and c.tag in BLOCK for c in k.kids)):
                t = text_of(k)
                if len(t) >= 25:
                    s = 1 + min(len(t) // 100, 5) + t.count(",")
                    p = k.parent
                    for lvl, anc in enumerate((p, p.parent if p else None)):
                        if anc is not None: scores[id(anc)] = scores.get(id(anc), (anc, 0))[1] + s / (1 if lvl == 0 else 2), 
            walk2(k)
    # (simplified accumulation below to keep tuple handling clear)
    scores = {}
    def add(anc, s):
        if anc is None: return
        o = scores.get(id(anc), [anc, 0]); o[1] += s; scores[id(anc)] = o
    def walk3(n):
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag in ("p", "pre", "blockquote", "li", "td") or (k.tag in ("div", "span") and not any(
                    not isinstance(c, str) and c.tag in BLOCK for c in k.kids)):
                t = text_of(k)
                if len(t) >= 25:
                    s = 1 + min(len(t) // 100, 5) + t.count(",")
                    add(k.parent, s); add(k.parent.parent if k.parent else None, s / 2)
            walk3(k)
    walk3(root)
    best_p = None; bs = 0
    for node, s in scores.values():
        if node.tag in ("html", "root"): continue
        tl = len(text_of(node)); ll = link_len(node)
        s = s * (1 - min(ll / max(tl, 1), 0.9))
        if s > bs: best_p, bs = node, s
    if best_sem is not None and len(text_of(best_sem)) >= 400:
        if best_p is None or len(text_of(best_sem)) >= 0.5 * len(text_of(best_p)): return best_sem
    return climb(best_p or best_sem or root)


def prose(n):
    """Total length of real paragraph text (p/li/blockquote/pre/dd blocks of >= 40 chars that are not mostly links)."""
    tot = 0
    def rec(x):
        nonlocal tot
        if x.tag in SKIP or x.tag in NOISE: return
        if x.tag in ("p", "li", "blockquote", "pre", "dd", "td"):
            t = text_of(x, False)
            if len(t) >= 40 and link_len(x) < 0.5 * len(t): tot += len(t)
            return
        for k in x.kids:
            if not isinstance(k, str): rec(k)
    rec(n); return tot


def climb(node):
    """Articles are often split over sibling containers (sections, divs). Move up to the nearest ancestor that holds
    clearly more prose (>= 1.4x), looking several levels up, since each single step may add little."""
    for _ in range(3):
        base = prose(node)
        if not base: break
        anc, hop, found = node.parent, 0, None
        while anc is not None and anc.tag not in ("html", "root") and hop < 6:
            pa = prose(anc)
            if pa >= 1.4 * base and pa >= 400: found = anc; break
            anc, hop = anc.parent, hop + 1
        if found is None: break
        node = found
    return node


TRACK_RE = re.compile(r"^(utm_.*|trk.*|source|ref|ref_src|fbclid|gclid|mc_.*|_f|session_redirect|guest.*|originalSubdomain|rcm|lipi|li_.*)$", re.I)
JUNK_PATH_RE = re.compile(r"/(uas/|login|signin|signup|authwall|checkpoint)", re.I)

def clean_url(href, base=""):
    """Absolute URL without tracking params; '' for sign-in/redirect links (useless and may carry session-ish data)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    u = urlsplit(urljoin(base, href))
    if JUNK_PATH_RE.search(u.path): return ""
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACK_RE.match(k)]
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))


# ---------- Markdown conversion ----------
def to_md(node, base=""):
    out = []
    def inline(n):
        s = []
        def rec(x):
            if isinstance(x, str): s.append(re.sub(r"\s+", " ", x)); return
            t = x.tag
            if t in SKIP: return
            if t == "sup" and ("reference" in x.get("class") or re.fullmatch(r"\[?\s*(\d+|[a-z]|note \d+)\s*\]?", text_of(x, False), re.I)): return   # footnote markers
            if t == "a" and re.fullmatch(r"\[\s*(\d+|[a-z]|note \d+)\s*\]", text_of(x, False), re.I): return
            if t == "br": s.append("\n"); return
            if t == "img":
                alt = x.get("alt").strip()
                if alt and len(alt) > 3: s.append(f"[image: {alt}]")
                return
            inner_start = len(s)
            for k in x.kids: rec(k)
            inner = "".join(s[inner_start:]); del s[inner_start:]
            if not inner.strip(): s.append(inner); return
            if t == "a" and x.get("href") and not x.get("href").startswith(("javascript:", "#")):
                h = clean_url(x.get("href"), base)
                s.append(f"[{inner.strip()}]({h})" if h else inner)
            elif t in ("strong", "b"): s.append(f"**{inner.strip()}**" + (" " if inner.endswith(" ") else ""))
            elif t in ("em", "i"): s.append(f"*{inner.strip()}*" + (" " if inner.endswith(" ") else ""))
            elif t == "code": s.append(f"`{inner.strip()}`")
            else: s.append(inner)
        rec(n)
        return re.sub(r"[ \t]+", " ", "".join(s)).strip()
    def block(n, depth=0):
        for k in n.kids:
            if isinstance(k, str):
                if k.strip(): out.append(inline(Node("span", kids=None) if False else _wrap(k)))
                continue
            t = k.tag
            if t in SKIP or t in NOISE and t != "header": continue
            if t == "header" and not k.get("class") == "": pass
            if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
                x = inline(k)
                if x: out.append("#" * int(t[1]) + " " + x)
            elif t == "p":
                x = inline(k)
                if x: out.append(x)
            elif t == "pre":
                out.append("```\n" + text_pre(k).strip("\n") + "\n```")
            elif t == "blockquote":
                sub = to_md(k, base)
                if sub: out.append("\n".join("> " + l for l in sub.split("\n")))
            elif t in ("ul", "ol"):
                items = [c for c in k.kids if not isinstance(c, str) and c.tag == "li"]
                for i, li in enumerate(items, 1):
                    inl = Node("li"); inl.kids = [c for c in li.kids if isinstance(c, str) or c.tag not in ("ul", "ol")]
                    x = inline(inl)
                    mark = f"{i}." if t == "ol" else "-"
                    if x: out.append("  " * depth + f"{mark} {x}")
                    for sub in li.kids:
                        if not isinstance(sub, str) and sub.tag in ("ul", "ol"):
                            lst = Node("div"); lst.kids = [sub]; block(lst, depth + 1)
            elif t == "table":
                rows = []
                def trs(x):
                    for c in x.kids:
                        if isinstance(c, str): continue
                        if c.tag == "tr": rows.append([inline(td).replace("|", "\\|") for td in c.kids if not isinstance(td, str) and td.tag in ("td", "th")])
                        else: trs(c)
                trs(k)
                rows = [r for r in rows if any(r)]
                if rows:
                    w = max(len(r) for r in rows)
                    rows = [r + [""] * (w - len(r)) for r in rows]
                    out.append("| " + " | ".join(rows[0]) + " |\n|" + "---|" * w + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows[1:]))
            elif t == "hr": out.append("---")
            elif t in ("div", "section", "article", "main", "figure", "figcaption", "details", "summary", "dl", "dt", "dd", "header", "li", "form", "center", "body", "span", "a", "font", "tbody", "thead", "tr", "td", "th"):
                # block container, or inline-only container -> treat as paragraph
                if any(not isinstance(c, str) and c.tag in BLOCK | {"h1"} for c in k.kids):
                    block(k, depth)
                else:
                    x = inline(k)
                    if x: out.append(x)
            else:
                x = inline(k)
                if x: out.append(x)
    block(node)
    md = "\n\n".join(o for o in out if o.strip())
    md = re.sub(r"\n{3,}", "\n\n", md)
    # drop consecutive duplicate paragraphs
    lines, prev = [], None
    for para in md.split("\n\n"):
        if para != prev: lines.append(para)
        prev = para
    return "\n\n".join(lines).strip()


def _wrap(s):
    n = Node("span"); n.kids = [s]; return n

def text_pre(n):
    out = []
    def rec(x):
        if isinstance(x, str): out.append(x)
        elif x.tag == "br": out.append("\n")
        else:
            for k in x.kids: rec(k)
    rec(n); return "".join(out)


# ---------- metadata ----------
def meta_get(t, *keys):
    for m in t.meta:
        k = (m.get("property") or m.get("name") or m.get("itemprop") or "").lower()
        if k in keys and m.get("content", "").strip(): return html.unescape(m["content"].strip())
    return ""

def ld_items(t):
    items = []
    def add(o):
        if isinstance(o, list): [add(x) for x in o]
        elif isinstance(o, dict):
            items.append(o)
            if "@graph" in o: add(o["@graph"])
    for raw in t.ld:
        try: add(json.loads(raw.strip()))
        except Exception:
            try: add(json.loads(re.sub(r"[\x00-\x1f]", " ", raw.strip())))
            except Exception: pass
    return items

def ld_types(o):
    ty = o.get("@type", "")
    return [x.lower() for x in (ty if isinstance(ty, list) else [ty]) if isinstance(x, str)]

def name_of(v):
    if isinstance(v, list): return ", ".join(filter(None, (name_of(x) for x in v)))
    if isinstance(v, dict): return v.get("name") or ""
    return v if isinstance(v, str) else ""

def _toks(x): return set(re.findall(r"\w{3,}", (x or "").lower()))

def structured(t):
    """Return dict(title, author, date, body, kind, description, site, comments) from JSON-LD + meta.
    A JSON-LD article is only trusted if it matches the page's own title (pages like profiles embed unrelated articles)."""
    d = dict(title="", author="", date="", body="", kind="", description="", site="", comments=[])
    page_title = meta_get(t, "og:title", "twitter:title") or t.title.strip()
    cands = []
    for o in ld_items(t):
        ty = set(ld_types(o))
        if ty & (POST_TYPES | ART_TYPES):
            cands.append((o, ty))
    chosen = None
    pt = _toks(page_title)
    for o, ty in cands:
        hl = _toks(str(o.get("headline") or o.get("name") or o.get("text") or ""))
        if len(cands) == 1 or not pt or not hl or len(hl & pt) / max(1, min(len(hl), len(pt))) >= 0.6:
            if chosen is None or len(str(o.get("articleBody") or o.get("text") or "")) > len(str(chosen[0].get("articleBody") or chosen[0].get("text") or "")): chosen = (o, ty)
    if chosen:
        o, ty = chosen
        body = o.get("articleBody") or o.get("text") or ""
        if isinstance(body, str):
            d["body"] = html.unescape(body).strip(); d["kind"] = "post" if ty & POST_TYPES else "article"
        jt = html.unescape(str(o.get("headline") or o.get("name") or ""))
        d["title"] = jt if (not pt or len(_toks(jt) & pt) / max(1, min(len(_toks(jt)), len(pt))) >= 0.5) else ""
        d["author"] = name_of(o.get("author")); d["date"] = str(o.get("datePublished") or o.get("dateCreated") or "")
        d["description"] = str(o.get("description") or "")
        if isinstance(o.get("comment"), list):
            for c in o["comment"][:30]:
                if isinstance(c, dict) and c.get("text"): d["comments"].append((name_of(c.get("author")), str(c["text"])))
    d["title"] = d["title"] or page_title
    d["author"] = d["author"] or meta_get(t, "author", "article:author", "twitter:creator", "byl")
    d["date"] = d["date"] or meta_get(t, "article:published_time", "date", "pubdate", "datepublished", "og:updated_time", "dc.date")
    d["description"] = d["description"] or meta_get(t, "og:description", "description", "twitter:description")
    d["site"] = meta_get(t, "og:site_name")
    return d


def find_time(root):
    def rec(n):
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag == "time" and k.get("datetime"): return k.get("datetime")
            r = rec(k)
            if r: return r
    return rec(root) or ""


def find_comments(root, base):
    """Best-effort: a container whose id/class is exactly comments/replies/discussion."""
    pat = re.compile(r"(^|[\s_-])(comments?|comment-list|commentlist|replies|discussion|responses)($|[\s_-])", re.I)
    best = None
    def rec(n):
        nonlocal best
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag in SKIP: continue
            if pat.search(tokens(k)) and k.tag in ("div", "section", "ol", "ul", "aside"):
                if best is None or len(text_of(k, False)) > len(text_of(best, False)): best = k
            rec(k)
    rec(root)
    if best is None: return ""
    md = to_md(best, base)
    return md[:8000] if len(md) > 80 else ""


# ---------- fetching ----------
class Fetched:
    def __init__(self, url, status=0, final=None, body="", ctype="", err="", cut=""):
        self.url, self.status, self.final, self.body, self.ctype, self.err = url, status, final or url, body, ctype, err
        self.cut = cut     # non-empty when the transfer itself was cut short (size cap / short read)

def normalize_url(url):
    """Percent-encode non-ASCII path/query and IDNA-encode the host, so international URLs work."""
    from urllib.parse import quote, urlsplit, urlunsplit
    u = urlsplit(url.strip())
    host_ = u.hostname or ""
    try: host_ = host_.encode("idna").decode("ascii")
    except Exception: pass
    netloc = (f"{u.username}@" if u.username else "") + host_ + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, netloc, quote(u.path, safe="/:@!$&'()*+,;=%~-._"), quote(u.query, safe="=&%+:/?@!$'()*,;~-._[]"), u.fragment))

RETRY_STATUS = {429, 500, 502, 503, 504}
_last_hit = {}                                       # host -> time of the previous request (politeness spacing)

def _polite_wait(host_, gap=0.4):
    t = _last_hit.get(host_, 0); d = gap - (time.time() - t)
    if d > 0: time.sleep(d)
    _last_hit[host_] = time.time()

def _is_challenge(hd, raw):
    """A bot-protection interstitial (Cloudflare etc.) is an access control, not a transient error: never retried or hammered."""
    return bool(hd and (hd.get("cf-mitigated") or "challenge" in (hd.get("cf-mitigated") or "").lower())) or b"cf-browser-verification" in raw[:4000] or b"Just a moment" in raw[:4000]

def http_get(url, headers=None, timeout=20, _retry=True, attempts=3):
    """GET with polite retries: exponential backoff + jitter on transient failures (timeouts, resets, 429/5xx), Retry-After honoured
    (waits at most 30 s in total), never on 401/403/404 or on bot-protection challenges, and requests to one host are spaced."""
    import random
    url = normalize_url(url)
    if urlparse(url).scheme not in ("http", "https"):          # never read local files (file://) or other schemes on a page's behalf
        return Fetched(url, 0, err=f"unsupported URL scheme '{urlparse(url).scheme}': only http and https are read")
    h = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
         "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip, deflate"}
    h.update(headers or {})
    slept = 0.0
    for attempt in range(1, (attempts if _retry else 1) + 1):
        _polite_wait(urlparse(url).netloc)
        req = urllib.request.Request(url, headers=h)
        cut = ""; err = None
        try:
            r = urllib.request.urlopen(req, timeout=timeout)
            status, final, hd = r.status, r.geturl(), r.headers
            try: raw = r.read(MAX_BYTES + 1)
            except Exception as e: raw = getattr(e, "partial", b""); cut = f"connection dropped mid-transfer ({type(e).__name__})"
            if len(raw) > MAX_BYTES: raw = raw[:MAX_BYTES]; cut = f"response larger than {MAX_BYTES // 1_000_000} MB, cut"
            cl = hd.get("Content-Length")
            if not cut and cl and cl.isdigit() and not hd.get("Content-Encoding") and len(raw) < int(cl): cut = f"received {len(raw)} of {cl} bytes"
        except urllib.error.HTTPError as e:
            status, final, hd = e.code, url, e.headers
            try: raw = e.read(5_000_000)
            except Exception: raw = b""
        except Exception as e:
            dns = isinstance(e, urllib.error.URLError) and ("Name or service not known" in str(e) or "nodename nor servname" in str(e))
            err = f"{type(e).__name__}: {e}"
            if dns or attempt >= attempts or not _retry: return Fetched(url, 0, err=err)
            wait = min(8, 1.0 * 2 ** (attempt - 1)) * (0.75 + random.random() / 2); time.sleep(wait); slept += wait
            continue
        if cut and "dropped" in cut and _retry and attempt < attempts: time.sleep(1.0 * attempt); continue     # a cut-off download is worth one more try
        transient = status in RETRY_STATUS and not _is_challenge(hd, raw)
        if transient and _retry and attempt < attempts and slept < 30:
            ra = (hd.get("Retry-After") or "").strip()
            wait = float(ra) if ra.isdigit() else min(8, 1.5 * 2 ** (attempt - 1)) * (0.75 + random.random() / 2)
            if wait > 30 - slept: break                       # the site asks for a longer pause than we will wait: stop, report rate-limited
            time.sleep(wait); slept += wait
            continue
        break
    enc = (hd.get("Content-Encoding") or "").lower()
    try:
        if enc == "gzip": raw = gzip.decompress(raw)
        elif enc == "deflate": raw = zlib.decompress(raw)
    except Exception: pass
    ct = hd.get("Content-Type", "")
    m = re.search(r"charset=([\w-]+)", ct, re.I) or re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:4096], re.I)
    cs = (m.group(1).decode() if m and isinstance(m.group(1), bytes) else (m.group(1) if m else "utf-8"))
    try: body = raw.decode(cs, "replace")
    except LookupError: body = raw.decode("utf-8", "replace")
    return Fetched(url, status, final, body, ct, cut=cut)


def find_browser():
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
        if os.path.exists(p): return p
    for n in ("google-chrome", "chromium", "chromium-browser", "chrome", "brave-browser", "microsoft-edge"):
        if shutil.which(n): return shutil.which(n)
    return None

def headless_dump(url, timeout=25):
    b = find_browser()
    if not b: return Fetched(url, 0, err="no Chrome/Chromium/Brave binary found")
    prof = tempfile.mkdtemp(prefix="webread-")
    try:
        r = subprocess.run([b, "--headless=new", "--disable-gpu", f"--user-data-dir={prof}",
                            f"--user-agent={UA}", "--virtual-time-budget=8000", "--dump-dom", url],
                           capture_output=True, timeout=timeout)
        body = r.stdout.decode("utf-8", "replace")
        return Fetched(url, 200 if body.strip() else 0, url, body, "text/html", "" if body.strip() else "empty DOM")
    except Exception as e:
        return Fetched(url, 0, err=f"headless failed: {type(e).__name__}")
    finally:
        shutil.rmtree(prof, ignore_errors=True)


# ---------- site handlers (public, documented endpoints only) ----------
def host(url):
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h

def _iso(ts):
    import datetime
    try: return datetime.datetime.fromtimestamp(float(ts), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception: return ""

def reddit(url):
    u = urlparse(url)
    if "/comments/" not in u.path: return None
    api = f"https://www.reddit.com{u.path.rstrip('/')}.json?limit=200&raw_json=1"
    f = http_get(api, {"Accept": "application/json"})
    if f.status != 200: return None
    try: data = json.loads(f.body)
    except Exception: return None
    post = data[0]["data"]["children"][0]["data"]
    md = [f"# {post.get('title','')}", f"*r/{post.get('subreddit')} · u/{post.get('author')} · score {post.get('score')}*", ""]
    if post.get("selftext"): md += [post["selftext"], ""]
    if post.get("url_overridden_by_dest") and not post.get("is_self"): md += [f"Link: {post['url_overridden_by_dest']}", ""]
    n = [0]
    def walk(children, depth):
        for c in children:
            if c["kind"] != "t1" or n[0] >= 60: continue
            d = c["data"]; n[0] += 1
            body = (d.get("body") or "").strip().replace("\n", "\n" + "  " * depth + "  ")
            md.append("  " * depth + f"- **u/{d.get('author')}** ({d.get('score')}): {body}")
            if isinstance(d.get("replies"), dict): walk(d["replies"]["data"]["children"], depth + 1)
    md.append("## Comments"); walk(data[1]["data"]["children"], 0)
    return dict(title=post.get("title", ""), author=post.get("author", ""), md="\n".join(md),
                date=_iso(post.get("created_utc")), method="reddit-json", kind="post")

def hn(url):
    m = re.search(r"[?&]id=(\d+)", url)
    if not m: return None
    def item(i): 
        f = http_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json")
        return json.loads(f.body) if f.status == 200 and f.body.strip() != "null" else None
    it = item(m.group(1))
    if not it: return None
    from concurrent.futures import ThreadPoolExecutor
    md = [f"# {it.get('title','')}", f"*by {it.get('by')} · {it.get('score','')} points*"]
    if it.get("url"): md.append(f"Link: {it['url']}")
    if it.get("text"): md.append(to_md(parse(it["text"]).root))
    md.append("## Comments")
    pool = ThreadPoolExecutor(16); nodes = {}; level = it.get("kids", [])[:15]; total = 0
    for _ in range(4):                       # up to 4 levels deep, each level fetched in parallel
        level = level[: max(0, 60 - total)]
        if not level: break
        got = list(pool.map(item, level)); nxt = []
        for i, c in zip(level, got):
            if c and not c.get("deleted") and not c.get("dead"):
                nodes[i] = c; total += 1; nxt += c.get("kids", [])[:3]
        level = nxt
    pool.shutdown()
    lines = []
    def render(ids, d):
        for i in ids:
            c = nodes.get(i)
            if c:
                lines.append("  " * d + f"- **{c.get('by')}**: " + re.sub(r"\s+", " ", to_md(parse(c.get("text", "")).root)))
                render(c.get("kids", []), d + 1)
    render(it.get("kids", [])[:15], 0)
    return dict(title=it.get("title", ""), author=it.get("by", ""), md="\n\n".join(md) + "\n\n" + "\n".join(lines),
                date=_iso(it.get("time")), method="hn-api", kind="post")

def twitter(url):
    m = re.search(r"/status(?:es)?/(\d+)", url)
    if not m: return None
    tid = m.group(1)
    tok = re.sub(r"(0+|\.)", "", _base36((int(tid) / 1e15) * 3.141592653589793))
    f = http_get(f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token={tok}&lang=en", {"Accept": "application/json"})
    if f.status != 200 or not f.body.strip(): return None
    try: d = json.loads(f.body)
    except Exception: return None
    if not d.get("text"): return None
    u = d.get("user", {})
    text = d["text"]
    for e in d.get("entities", {}).get("urls", []): text = text.replace(e["url"], e.get("expanded_url", e["url"]))
    md = [f"**{u.get('name')}** (@{u.get('screen_name')}) · {d.get('created_at','')}", "", text]
    if d.get("quoted_tweet"): md += ["", f"> Quoted @{d['quoted_tweet'].get('user',{}).get('screen_name')}: {d['quoted_tweet'].get('text','')}"]
    for ph in d.get("photos", []) or []: md.append(f"[image]({ph.get('url')})")
    md.append(f"\n*{d.get('favorite_count',0)} likes · {d.get('conversation_count',0)} replies*")
    return dict(title=f"Post by @{u.get('screen_name')}", author=u.get("name", ""), md="\n".join(md),
                date=d.get("created_at", ""), method="x-syndication", kind="post")

def _base36(x):
    ip = int(x); fp = x - ip; digs = "0123456789abcdefghijklmnopqrstuvwxyz"
    s = ""
    while ip: s = digs[ip % 36] + s; ip //= 36
    s = (s or "0") + "."
    for _ in range(12):
        fp *= 36; d = int(fp); s += digs[d]; fp -= d
    return s

def wikipedia(url):
    """Wikimedia's documented REST endpoint (identifying UA, as their API policy asks): full Parsoid HTML, no rate-limit fights."""
    u = urlparse(url)
    if not u.path.startswith("/wiki/") or ":" in u.path[6:].split("/")[0] and not u.path[6:].startswith(("Wikipedia:",)) and False: return None
    title = u.path[6:]
    f = http_get(f"https://{u.hostname}/api/rest_v1/page/html/{title}", {"User-Agent": "web-reader/1.0 (local page-reading tool)", "Accept": "text/html"})
    if f.status != 200 or "html" not in f.ctype.lower(): return None
    ex = extract_html(f.body, url, 200, f.cut)
    ex["title"] = ex["title"] or title.replace("_", " ")
    res = build(url, ex, "wikipedia-rest", 200)
    return dict(_built=res)

HANDLERS = {"en.wikipedia.org": wikipedia, "reddit.com": reddit, "old.reddit.com": reddit, "news.ycombinator.com": hn,
            "x.com": twitter, "twitter.com": twitter, "mobile.twitter.com": twitter}


# ---------- segmentation: article body vs comments vs page extras ----------
COMMENT_H = r"(?:top |all |reader )?(?:\d+ )?comments?|leave a (?:reply|comment)|join the discussion|post a comment"
COMMENT_AMBIG_H = r"discussion(?: about.*)?|responses?|replies|conversation|reactions?"     # also ordinary section titles: need evidence
COMMENT_CUES = re.compile(r"\b(reply|like|report|share|upvote|downvote|permalink|\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|points?|karma|copy link|joined)\b|@\w+", re.I)
EXTRAS_H = (r"(?:related(?: articles| posts| stories| content| reading| links| topics| coverage)?|more (?:from|stories|articles|posts|on)\b.*|"
            r"you (?:might|may) (?:also )?(?:like|enjoy)|recommended(?: for you| reading| articles)?|read (?:next|more|also)|share(?: this.*)?|"
            r"newsletter|subscribe.*|sign up.*|about the author|ready for more\??|trending.*|popular.*|further reading|see also|references|"
            r"external links|notes|footnotes|sources|bibliography|categories|tags|citations|more to explore|latest (?:posts|news|articles)|"
            r"most read|keep reading|up next|advertisement|top stories|editor.?s picks|next article|previous article)")
HEAD_RE = re.compile(r"^#{1,6}\s*[*_]*\s*(?P<h>.+?)\s*[*_]*\s*$")

def _plain_head(p):
    m = HEAD_RE.match(p.split("\n")[0])
    if not (m and "\n" not in p.strip()): return None
    h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group("h")).strip().lower()
    return re.sub(r"\s*(\(\d[\d,]*\)|[·•|]\s*\d[\d,]*|\[\d+\])\s*$", "", h).strip()      # "Top comments (57)" -> "top comments"

def _linky(p):
    """paragraph that is only links / separators / tiny boilerplate: nav, tag lists, 'share' rows, footers."""
    lines = [l for l in p.split("\n") if l.strip()]
    if lines and all(LINK_BULLET.match(l) for l in lines): return True
    nolinks = re.sub(r"\[[^\]]*\]\([^)]*\)", " ", p)
    n_links = len(re.findall(r"\]\(", p))
    rest = [w_ for w_ in re.findall(r"\w+", nolinks)]
    if n_links >= 1 and len(rest) <= 5 and not p.lstrip().startswith(("#", ">", "```", "|")): return True
    if re.search(r"(all rights reserved|©|copyright|privacy policy|terms of (use|service)|cookie (policy|settings)|report abuse|code of conduct)", p, re.I) and words(p) < 40: return True
    return False

def segment(md):
    """Split Markdown into (body, comments, extras). Only cuts at known end-of-article headings in the second half;
    trailing link-only blocks (footer/nav/tag rows) go to extras. Nothing is discarded: extras stay available (--extras)."""
    paras = md.split("\n\n"); wc = [words(x) for x in paras]; total = sum(wc) or 1
    cut = None; kind = None; cum = 0
    for i, p in enumerate(paras):
        h = _plain_head(p)
        if h and cum >= 120:                      # comment sections may be most of the page; extras only count in the second half
            if re.fullmatch(COMMENT_H, h): cut, kind = i, "comments"; break
            if re.fullmatch(COMMENT_AMBIG_H, h):
                tail_sample = "\n\n".join(paras[i + 1:i + 40])[:6000]
                if len(COMMENT_CUES.findall(tail_sample)) >= max(4, len(tail_sample.split()) // 250): cut, kind = i, "comments"; break
            if cum >= 0.45 * total and re.fullmatch(EXTRAS_H, h): cut, kind = i, "extras"; break
        cum += wc[i]
    comments = extras = ""
    if cut is not None:
        tail = "\n\n".join(paras[cut:]); paras = paras[:cut]
        if kind == "comments": comments = tail
        else: extras = tail
    moved = []
    while paras and (not paras[-1].strip() or _linky(paras[-1])) and len(paras) > 3: moved.append(paras.pop())
    if moved: extras = "\n\n".join(reversed(moved)) + ("\n\n" + extras if extras else "")
    return "\n\n".join(paras).strip(), comments.strip(), extras.strip()


# ---------- completeness signals ----------
GATE_PATTERNS = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate_patterns.json"), encoding="utf-8"))
GATE_PROMPT = re.compile("|".join(GATE_PATTERNS), re.I)       # the same list is embedded in extract_dom.js (tests/test_gate_patterns.py keeps them in sync)

READ_MORE_END = re.compile(r"(\.\.\.|…|\[…\]|\[\.\.\.\]|read (the )?(full|more|rest)|continue reading|view (the )?full|see (the )?full)[\s)\]*_]*$", re.I)
COLLAPSED_RE = re.compile(r"^\W*(see|show|read|view|load)\s+(more|full|all|rest|previous|older)( (comments|replies|posts|story|article))?\W*$", re.I)

def ld_flags(t):
    """From JSON-LD: declared wordCount and paywall declaration (Google's isAccessibleForFree=false / hasPart.cssSelector)."""
    wc = 0; paywalled = False; sel = ""
    def free_false(o):
        v = o.get("isAccessibleForFree")
        return v is False or (isinstance(v, str) and v.strip().lower() == "false")
    for o in ld_items(t):
        ty = set(ld_types(o))
        if not (ty & (ART_TYPES | POST_TYPES | {"webpage", "creativework"})): continue
        try: wc = max(wc, int(str(o.get("wordCount") or 0).strip() or 0))
        except Exception: pass
        if free_false(o): paywalled = True
        for part in ([o.get("hasPart")] if isinstance(o.get("hasPart"), dict) else (o.get("hasPart") or [])):
            if isinstance(part, dict) and free_false(part): paywalled = True; sel = str(part.get("cssSelector") or "")
    return wc, paywalled, sel

def find_issues(t, sd, body, raw_html_cut, main_node):
    """Evidence that `body` is cut short. severity: high -> verdict becomes PARTIAL; low -> informational note."""
    issues = []; n = words(body)
    wc, paywalled, sel = ld_flags(t)
    if raw_html_cut: issues.append(("high", f"HTML transfer was cut short: {raw_html_cut}"))
    if wc >= 150 and n < 0.7 * wc: issues.append(("high", f"extracted {n} words but the page declares wordCount={wc}"))
    if paywalled:
        full = n >= max(400, (wc or 0) * 0.75)       # the whole text is present in the page (gate is only visual)
        issues.append(("low" if full else "high", "page declares paywalled content (isAccessibleForFree=false" + (f", selector {sel}" if sel else "") + ")" +
                       ("; the full text was nevertheless present in the page" if full else "; only the free part is available")))
    text = text_of(t.root, False)[:4000]
    m = re.search(r"\b(\d{1,3})\s*[- ]?(?:min|minute)s?\b[^.]{0,12}\bread", text, re.I)
    if m and int(m.group(1)) >= 4 and n < 0.4 * int(m.group(1)) * 200:
        issues.append(("high", f"page says '{m.group(0)}' (~{int(m.group(1)) * 200} words) but only {n} words were extracted"))
    tail_paras = [p for p in body.split("\n\n") if p.strip()][-2:]
    for p in tail_paras:                                           # a truncated page usually ends with its own gate prompt, in the site's language
        g = GATE_PROMPT.search(p)
        if g and words(p) <= 45:
            issues.append(("high", f"content ends with a gate prompt ('{g.group(0)}'): the rest is behind a login/paywall")); break
    last = [p for p in body.split("\n\n") if p.strip() and not p.lstrip().startswith(("#", "```", "|", "- ", "> ")) and not _linky(p)]
    if last and n >= 80:
        lp = last[-1].strip()
        if READ_MORE_END.search(lp): issues.append(("high", f"content ends with a continuation marker: '{lp[-60:]}'"))
        elif not re.search(r"[.!?:;)\]\"'”’»…`*_\d]$", lp) and words(lp) >= 6: issues.append(("low", f"last paragraph does not end like a sentence: '{lp[-50:]}'"))
    d = (sd.get("description") or "").strip().rstrip("….").strip()
    if len(d) > 60 and n >= 80:
        norm = lambda x: re.sub(r"\W+", " ", x.lower()).strip()
        if norm(d)[:50] not in norm(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", body)): issues.append(("low", "page's own summary text was not found in the extracted body (beginning may be missing, or the summary is custom)"))
    return issues


# ---------- pagination ----------
PAGE_URL_RE = re.compile(r"([?&](?:page|p|paged|pg|pagenum)=(\d+))|(/page/(\d+))|(/(\d{1,3})/?$)|([-_](\d{1,3})(?:\.html?)?/?$)", re.I)

def _page_no(url):
    m = PAGE_URL_RE.search(urlparse(url).path + ("?" + urlparse(url).query if urlparse(url).query else ""))
    if not m: return None
    return int(next(g for g in m.groups()[1::2] if g))

def find_next(root, url):
    """Conservative: an in-page 'next' link on the same host whose URL carries a page number one higher than this page's."""
    base = urlparse(url); cur = _page_no(url) or 1
    best = None
    def rec(n):
        nonlocal best
        for k in n.kids:
            if isinstance(k, str): continue
            if k.tag == "a" and k.get("href"):
                label = text_of(k, False).strip().lower(); rel = k.get("rel").lower()
                if "next" in rel or re.fullmatch(r"(next( page)?|continue( reading)?|older|[»›>]+|page \d+|\d+)", label):
                    u = urljoin(url, k.get("href")); pu = urlparse(u)
                    if pu.netloc == base.netloc and pu.path == base.path or (pu.netloc == base.netloc and _page_no(u) == cur + 1):
                        if _page_no(u) == cur + 1 and u.split("#")[0] != url: best = best or u.split("#")[0]
            rec(k)
    rec(root); return best


# ---------- gates ----------
def classify_gate(status, wall, best_words, raw_words, md_words):
    w_ = (wall or "").lower()
    if status in (404, 410): return "not-found"
    if status == 429: return "rate-limited"
    if re.search(r"captcha|verify (that )?you are|just a moment|access denied|unusual traffic|robot|security verification", w_) or status in (403, 429, 999, 401) and not w_: return "bot-check"
    if status in (403, 401, 999) and not re.search(r"sign in|log ?in|join|create (a )?(free )?account", w_): return "bot-check"     # e.g. Cloudflare "enable cookies" 403
    if re.search(r"sign in|log ?in|join|create (a )?(free )?account|already a member", w_): return "login"
    if re.search(r"subscribe|member-only|unlock|premium|continue reading|unlimited access|full story|paywall|abonn|abo\b|weiterlesen|suscr|assin|abbon|spiegel\+|reste", w_): return "paywall"
    if re.search(r"cookie|consent", w_): return "consent"
    if re.search(r"javascript", w_) or (md_words < 20 and raw_words < 60): return "js-required"
    return ""

GATE_NEXT = {
    "login": "login wall: if the content is not in the HTML, read it in the user's own logged-in Chrome (SKILL.md Step 2). If they are not logged in, say so; do not enter credentials.",
    "paywall": "paywall: report only what is visible (PARTIAL). Do not try to bypass it. If the user subscribes, their logged-in Chrome (Step 2) will show the full text.",
    "bot-check": "bot check/blocked: the user's real Chrome often passes passive checks (Step 2, wait ~5 s). Never solve CAPTCHAs; if one is shown, report it.",
    "consent": "consent wall: in Chrome, choose the privacy-preserving option (reject/decline non-essential) if it blocks the content.",
    "js-required": "needs JavaScript rendering: use the Chrome tier (Step 2).",
    "rate-limited": "rate limited (HTTP 429): wait and retry later; do not hammer the site. The user's Chrome may still load it.",
    "unsupported": "not a text resource (image/audio/video): nothing to read. Tell the user; for an image they can paste or save it so you can look at it. Do not use the browser tier.",
    "not-found": "page not found (HTTP 404/410): check the URL; do not guess its content.",
}


# ---------- RSS / Atom ----------
def feed_to_md(body, url):
    import xml.etree.ElementTree as ET
    try: root = ET.fromstring(body.encode("utf-8", "replace"))
    except Exception: return None
    ln = lambda e: e.tag.split("}")[-1]
    title = ""; items = []
    for e in root.iter():
        if ln(e) in ("item", "entry"):
            it = dict(title="", link="", date="", body="", summary="")
            for c in e:
                t_ = ln(c)
                if t_ == "title": it["title"] = "".join(c.itertext()).strip()
                elif t_ == "link": it["link"] = it["link"] or c.get("href") or (c.text or "").strip()
                elif t_ in ("pubDate", "published", "updated", "date"): it["date"] = it["date"] or (c.text or "").strip()
                elif t_ in ("encoded", "content") and (c.text or len(c)): it["body"] = c.text or "".join(c.itertext())
                elif t_ in ("description", "summary"): it["summary"] = c.text or ""
            items.append(it)
        elif ln(e) == "title" and not title and not items: title = (e.text or "").strip()
    if not items: return None
    out = [f"# Feed: {title or url}", f"*{len(items)} entries*", ""]
    full = 0
    for it in items:
        out.append(f"## [{it['title']}]({it['link']})" + (f"  \n*{it['date']}*" if it["date"] else ""))
        txt_ = it["body"] or it["summary"]
        if it["body"]: full += 1
        out.append(to_md(parse(txt_).root, it["link"] or url) if txt_ else "*(no text in feed)*")
        if not it["body"]: out.append("*(feed provides only a summary; open the entry link for the full article)*")
        out.append("")
    return "\n".join(out), len(items), full


# ---------- main pipeline ----------
def page_md(html_text, url):
    """Light extraction of a follow-up page (pagination): body Markdown only."""
    t = parse(html_text); prune(t.root); main = pick_main(t.root)
    return segment(strip_nav_runs(to_md(main, url)))[0], t

def label(n):
    """All text under a node, INCLUDING buttons (text_of() deliberately skips them)."""
    return re.sub(r"\s+", " ", "".join(x if isinstance(x, str) else label(x) for x in n.kids)).strip()

def count_collapsed(root):
    """'See more / Show more / Read more' controls (aria-expanded=false or labelled) inside article/main areas, before prune() strips buttons."""
    n = 0
    def rec(x, inside):
        nonlocal n
        for k in x.kids:
            if isinstance(k, str): continue
            ins = inside or k.tag in ("article", "main") or k.get("role") == "main"
            if ins and k.tag in ("button", "a", "span", "div", "summary") and COLLAPSED_RE.match(label(k)) and (k.get("aria-expanded") == "false" or k.tag == "button" or k.get("role") == "button"): n += 1
            rec(k, ins)
    rec(root, False); return n

def extract_html(body, url, status=200, cut="", fetch_next=None):
    t = parse(body)
    sd = structured(t)
    collapsed = count_collapsed(t.root)
    removed = prune(t.root)
    main = pick_main(t.root)
    md_full = strip_nav_runs(to_md(main, url))
    bodymd, seg_comments, extras = segment(md_full)
    mt = text_of(main, False); density = link_len(main) / max(1, len(mt))
    date = sd["date"] or find_time(main) or find_time(t.root)
    comments = find_comments(t.root, url) if main is not None else ""
    if comments and comments[:200] in bodymd: comments = ""
    comments = comments or seg_comments
    # pagination: follow clear "next page" links (same host, page number +1), bounded
    pages = 1; nxt = find_next(t.root, url) if fetch_next else None; seen = {url}
    while nxt and nxt not in seen and pages < 15:
        seen.add(nxt)
        got = fetch_next(nxt)
        if not got: break
        h2, cut2 = got
        b2, t2 = page_md(h2, nxt)
        if words(b2) < 30: break
        # drop a repeated leading title heading
        first = b2.split("\n\n")[0]
        if first.startswith("#") and first in bodymd: b2 = b2[len(first):].lstrip()
        bodymd += "\n\n" + b2; pages += 1; cut = cut or cut2
        nxt = find_next(t2.root, nxt)
    raw_text = text_of(t.root, False)
    # wall phrases count only OUTSIDE the article prose (overlays, banners, surrounding page) or in its closing paragraphs;
    # an article that merely talks about subscribing is not gated
    outside = raw_text.replace(re.sub(r"\s+", " ", text_of(main, False)).strip(), " ", 1) if main is not None else raw_text
    closing = " ".join(bodymd.split("\n\n")[-2:])
    wall = WALL_RE.search(outside[:20000] + " " + " ".join(removed) + " " + closing) or GATE_PROMPT.search(" ".join(removed))
    issues = find_issues(t, sd, bodymd, cut, main)
    if collapsed: issues.append(("low", f"{collapsed} collapsed 'show/see more' control(s): some text may be hidden (the browser tier can expand them)"))
    return dict(title=sd["title"], author=sd["author"], date=date, md=bodymd, extras=extras, sd=sd, comments=comments, link_density=density,
                wall=wall.group(0) if wall else "", overlay_removed=len(removed),
                wall_in_body=bool(WALL_RE.search(bodymd) or GATE_PROMPT.search(bodymd[-600:])), collapsed=collapsed, raw_words=len(raw_text.split()),
                issues=issues, pages=pages)


LINK_BULLET = re.compile(r"^\s*(- |\d+\. )?\[[^\]]*\]\([^)]*\)\s*$")

def strip_nav_runs(md, min_run=8):
    """Drop runs of >= min_run pure-link bullets (menus, language lists) that appear before the first real paragraph."""
    paras = md.split("\n\n"); out = []; i = 0; seen_body = False
    while i < len(paras):
        p = paras[i]
        if not seen_body and LINK_BULLET.match(p.split("\n")[0] or ""):
            j = i
            while j < len(paras) and all(LINK_BULLET.match(l) for l in paras[j].split("\n") if l.strip()): j += 1
            if j - i >= min_run or len(paras[i].split("\n")) >= min_run: i = j; continue
        if not p.lstrip().startswith(("#", "- ", "|", ">", "```", "[")) and words(p) >= 30: seen_body = True
        out.append(p); i += 1
    return "\n\n".join(out)


def words(s): return len(re.findall(r"\w+", s))

def assess(r, status):
    """verdict ok|partial|failed with reasons + gate. Never claims ok for walled/empty/truncated pages."""
    reasons = []
    md_words = words(r["md"]); sd = r.get("sd", {}); body_words = words(sd.get("body", ""))
    is_post = sd.get("kind") == "post" or r.get("kind") == "post"
    if status in (401, 403, 429, 451, 999) or status >= 500: reasons.append(f"HTTP {status}")
    if status == 404: reasons.append("HTTP 404 (page not found or hidden from anonymous visitors)")
    best = max(md_words, body_words)
    if r["wall"]:
        if best >= 400: reasons.append(f"login/paywall overlay text present ('{r['wall']}') but full content was in the page and extracted")
        else: reasons.append(f"wall/robot-check text detected: '{r['wall']}'")
    need = 8 if is_post else (15 if (status == 200 and not r["wall"] and r.get("raw_words", 999) < 400) else 120)
    if best < need: reasons.append(f"only {best} words of content")
    gate = classify_gate(status, r["wall"], best, r.get("raw_words", 999), md_words)
    high = False
    for sev, msg in r.get("issues", []):                       # completeness evidence is always reported
        if sev == "high": reasons.append("INCOMPLETE: " + msg); high = True
        else: reasons.append("note: " + msg)
    if high:                                                   # do not contradict the INCOMPLETE finding with "full content was present"
        reasons = [x for x in reasons if "full content was in the page" not in x and "nevertheless present" not in x]
    if r.get("pages", 1) > 1: reasons.append(f"stitched {r['pages']} pages")
    if high and not gate: gate = "paywall" if re.search(r"gate prompt|paywall|wordCount", " ".join(reasons)) else gate
    if status in (404, 410): return "failed", reasons, gate
    if status in (401, 403, 429, 451, 999):
        return ("partial" if best >= 400 else "failed"), reasons, gate
    if best < 8: return "failed", reasons, gate
    if r["wall"] and best < 400:
        if not r.get("wall_in_body") and best >= 15 and r.get("overlay_removed") and gate == "login" and not re.search(r"subscri|premium|member-only|unlock|paywall|abonn", r["wall"], re.I):
            # sign-in overlay sits ON TOP of real post text that is in the HTML (public LinkedIn/X-style posts). Short posts are legitimate.
            last = (r["md"].strip().split("\n\n") or [""])[-1].rstrip(" *_)\"'”’]")
            cut = r.get("collapsed") or not re.search(r"[.!?:;。！？)\]\"”’]$|[\U0001F300-\U0001FAFF]$", last) or high
            if not cut:
                reasons.append("note: sign-in overlay present, but the whole short post is in the page (nothing cut off)")
                return "ok", reasons, ""
            reasons.append("the post text under the overlay looks cut off (collapsed 'see more' or no sentence ending): read it in the logged-in Chrome (Step 2) for the rest")
            return "partial", reasons, gate or "login"
        return ("partial" if best >= 40 else "failed"), reasons, gate
    if best < need: return "partial", reasons, gate
    if "+meta" in r.get("_method", "") and best < 120 and not is_post: return "partial", reasons, gate
    verdict = "partial" if high else "ok"
    if verdict != "ok" and not gate and best < 120 and not is_post: gate = "js-required"      # little text in a large page: usually a client-rendered app
    return verdict, reasons, (gate if verdict != "ok" else "")


def build(url, r, method, status, extra_notes=()):
    sd = r.get("sd") or {}
    body = r["md"]
    # prefer JSON-LD body when the visible body is much shorter (SSR trimmed / overlay hid it)
    if sd.get("body") and words(sd["body"]) > 1.5 * words(body) + 20:
        body = sd["body"]; method += "+jsonld"
    elif r.get("link_density", 0) > 0.5 and words(body) < 400 and sd.get("description"):
        body = sd["description"] + "\n\n*(the rendered page is mostly navigation; only the page description/metadata was available)*"
        method += "+meta"; extra_notes = list(extra_notes) + ["body was mostly navigation links; used page description"]
        r = dict(r, md=body, wall=r["wall"] or "")
    elif words(body) < 40 and sd.get("description") and sd["description"] not in body:
        body = (body + "\n\n" if body else "") + sd["description"] + "\n\n*(only the page's summary/description was available)*"
        method += "+meta"
    ttl = (r.get("title") or "").strip()
    if ttl and 3 < len(ttl) <= 150 and not body.lstrip().startswith("#") and ttl.lower()[:40] not in body[:400].lower():
        body = f"# {ttl}\n\n{body}"
    r = dict(r, md=body, _method=method)
    verdict, reasons, gate = assess(r, status)
    if verdict != "ok" and not gate and words(body) < 120 and status == 200:
        gate = "js-required"
        if not reasons: reasons = [f"only {words(body)} words of content: the text is probably rendered by JavaScript"]
    if verdict == "failed" and words(body) > 0:   # a failed page's boilerplate (404 template, bot wall) must not pose as content
        reasons.append(f"discarded {words(body)} words of error/wall boilerplate"); body = ""
    return dict(url=url, method=method, status=status, verdict=verdict, reasons=list(reasons) + list(extra_notes), gate=gate,
                title=(r.get("title") or "").strip(), author=r.get("author") or "", date=r.get("date") or "",
                words=words(body), body=body, comments=r.get("comments", ""), extras=r.get("extras", ""),
                overlay_removed=r.get("overlay_removed", 0), pages=r.get("pages", 1))


def _result(url, method, status, verdict, body, reasons=(), title="", author="", date="", gate="", comments="", extras=""):
    return dict(url=url, method=method, status=status, verdict=verdict, reasons=list(reasons), gate=gate, title=title, author=author,
                date=date, words=words(body), body=body, comments=comments, extras=extras, overlay_removed=0, pages=1)



# ---------- alternates: other PUBLIC representations of the same page (no access control involved) ----------
ALT_MD_RE = re.compile(r'<link[^>]+rel=["\']alternate["\'][^>]+type=["\']text/markdown["\'][^>]*>|<link[^>]+type=["\']text/markdown["\'][^>]+rel=["\']alternate["\'][^>]*>', re.I)
AMP_RE = re.compile(r'<link[^>]+rel=["\']amphtml["\'][^>]*>', re.I)
STATE_RE = re.compile(r'<script[^>]*(?:id=["\'](__NEXT_DATA__|__NUXT_DATA__|__APOLLO_STATE__|__remixContext)["\']|type=["\']application/json["\'])[^>]*>(.*?)</script>|window\.(__INITIAL_STATE__|__PRELOADED_STATE__|__NUXT__)\s*=\s*(\{.*?\})\s*;?\s*</script>', re.S | re.I)
BODY_KEYS = ("articleBody", "body", "content", "text", "html", "description", "markdown", "bodyHtml", "contentHtml", "story")

def _href(tag):
    m = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
    return html.unescape(m.group(1)) if m else None

def embedded_state_text(body):
    """Largest article-like text blobs inside hydration JSON (Next/Nuxt/Redux state): the text the JS app would render."""
    best = ""
    for m in STATE_RE.finditer(body):
        raw = m.group(2) or m.group(4) or ""
        try: data = json.loads(raw)
        except Exception: continue
        stack = [data]; seen = 0
        while stack and seen < 200000:
            o = stack.pop(); seen += 1
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, str) and k in BODY_KEYS and len(v) > len(best) and len(v) > 600:
                        best = v
                    elif isinstance(v, (dict, list)): stack.append(v)
            elif isinstance(o, list): stack.extend(x for x in o if isinstance(x, (dict, list)))
    if not best: return ""
    if "<" in best and re.search(r"</?(p|div|br|h\d|li)\b", best, re.I):
        ex = extract_html("<html><body><article>" + best + "</article></body></html>", "http://x/")
        return ex["md"] if ex.get("md") else ""
    return best

def md_to_html(md_):
    out = []
    for para in re.split(r"\n\s*\n", md_.strip()):
        para = para.strip()
        m = re.match(r"(#{1,6})\s+(.*)", para)
        if m: out.append(f"<h{len(m.group(1))}>{html.escape(m.group(2))}</h{len(m.group(1))}>")
        else: out.append("<p>" + html.escape(para).replace("\n", "<br>") + "</p>")
    return "".join(out)

def recover_alternates(f, url, log=lambda m: None):
    """Try other public representations when the main HTML was partial/failed. Returns a result dict or None."""
    cands = []
    for tag in ALT_MD_RE.findall(f.body)[:1]:
        h = _href(tag)
        if h: cands.append(("alt-markdown", urljoin(f.final, h)))
    for tag in AMP_RE.findall(f.body)[:1]:
        h = _href(tag)
        if h and h != f.final: cands.append(("amp", urljoin(f.final, h)))
    out = []
    st = embedded_state_text(f.body)
    if st and words(st) >= 80: out.append(("embedded-state", st, f.status))
    for kind, u in cands:
        g = http_get(u)
        if g.err or g.status != 200: continue
        if "markdown" in g.ctype.lower(): out.append((kind, g.body, 200))
        else:
            ex = extract_html(g.body, g.final, 200, g.cut)
            if ex.get("md"): out.append((kind, ex["md"], 200))
    if not out: return None
    kind, md_, _ = max(out, key=lambda x: words(x[1]))
    log(f"recovered via {kind}: {words(md_)} words")
    return dict(kind=kind, md=md_)


LOGIN_PATH_RE = re.compile(r"/(authwall|login|log-in|signin|sign-in|sign_in|uas/login|checkpoint|sso|accounts/login|i/flow/login|auth/login|users/sign_in)(/|$|\?)", re.I)
LOGIN_TITLE_RE = re.compile(r"^\s*(log ?in|sign ?in|sign up|join|authenticate|just a moment|attention required|access denied|security check)\b|\| (log ?in|sign ?in)\b|linkedin login", re.I)

def login_redirect(requested, f):
    """True when the request was bounced to a sign-in page (HTTP redirect or a page that is itself a login screen)."""
    fp, rp = urlparse(f.final), urlparse(requested)
    if f.final != requested and LOGIN_PATH_RE.search(fp.path + ("?" if fp.query else "")) and not LOGIN_PATH_RE.search(rp.path): return True
    m = re.search(r"<title[^>]*>(.*?)</title>", f.body[:20000], re.S | re.I)
    return bool(m and LOGIN_TITLE_RE.search(html.unescape(m.group(1)).strip()) and re.search(r"type=[\"']?password|name=[\"']?session_key|<form", f.body[:60000], re.I)
                and len(re.findall(r"<p[ >]", f.body)) < 8)

import sources
sources.W = sys.modules[__name__]

def read_url(url, force=None, log=lambda *_: None):
    """Try tiers in order; return the best result dict."""
    attempts = []
    h = host(url)
    if force in (None, "api"):
        for rx, fn in sources.URL_HANDLERS:
            if rx.match(url):
                try:
                    r = fn(url); b = r and r.get("_built")
                    if b and (b["verdict"] != "failed" or b.get("gate")): return b      # an explicit gate (e.g. private Google Doc) is the answer; plain HTML cannot do better
                    attempts.append(f"{fn.__name__} handler: " + ("; ".join(b["reasons"]) if b else "not applicable / nothing returned (fell back to HTML)"))
                except Exception as e:
                    attempts.append(f"{fn.__name__} handler error: {type(e).__name__}: {e}")
                log(attempts[-1]); break
    if force in (None, "api") and h in HANDLERS:
        try:
            r = HANDLERS[h](url)
            if r and r.get("_built") and r["_built"]["verdict"] != "failed": return r["_built"]
            if r and r.get("md") and words(r["md"]) >= 5:
                return _result(url, r["method"], 200, "ok", r["md"], title=r["title"], author=r["author"], date=r["date"])
            attempts.append(f"{h} API handler returned nothing (fell back to HTML)")
        except Exception as e:
            attempts.append(f"{h} API handler error: {type(e).__name__}")
        log(attempts[-1])
    best = None
    if force in (None, "http") and re.search(r"\.pdf(?:$|[?#])", url, re.I):      # obvious PDF: one download, not two
        res = sources.pdf_result(url)["_built"]
        if res["verdict"] != "failed" or res.get("gate"): return res
        attempts += res["reasons"]
    if force in (None, "http"):
        f = http_get(url)
        fetch_next = lambda u: (lambda g: (g.body, g.cut) if g.status == 200 and not g.err else None)(http_get(u))
        if f.err: attempts.append(f"http: {f.err}")
        elif f.status in (403, 429) and re.search(r"rate limit", f.body[:800], re.I):
            attempts.append(f"http: HTTP {f.status}: the site's rate limit is used up (unauthenticated clients get a small quota). Wait and retry later; do not hammer it")
            best = _result(f.final, "http", f.status, "failed", "", attempts[:], gate="rate-limited")
        elif f.status == 200 and ("application/pdf" in f.ctype.lower() or f.body[:5] == "%PDF-"):
            res = sources.pdf_result(f.final)["_built"]; res["reasons"] = attempts + res["reasons"]; return res
        elif f.status == 200 and re.search(r"\.(docx|pptx|xlsx)(\?|$)", f.final.lower()) and not f.body[:200].lower().lstrip().startswith(("<!doctype", "<html")):
            res = sources.office_result(f.final, re.search(r"\.(docx|pptx|xlsx)", f.final.lower()).group(1))["_built"]; res["reasons"] = attempts + res["reasons"]; return res
        elif f.status == 200 and f.ctype.lower().startswith("image/"):
            res = sources.image_result(f.final)["_built"]; res["reasons"] = attempts + res["reasons"]; return res
        elif f.status == 200 and re.match(r"(audio|video)/", f.ctype.lower()):
            return _result(f.final, "http", 200, "failed", "", attempts + [f"this URL is {f.ctype.split('/')[0]} content ({f.ctype}), not text: web-reader cannot read it; it would need a transcript"], gate="unsupported")
        elif f.status == 200 and login_redirect(url, f):
            attempts.append(f"http: redirected to a sign-in page ({f.final.split('?')[0]}); nothing of the page itself is served to anonymous visitors")
            best = _result(f.final, "http", 200, "failed", "", attempts[:], gate="login")
        elif f.status == 200 and (("xml" in f.ctype.lower() or "rss" in f.ctype.lower() or "atom" in f.ctype.lower() or f.body.lstrip()[:200].lower().startswith(("<?xml", "<rss", "<feed")))
                                  and re.search(r"<(rss|feed|rdf:RDF)\b", f.body[:3000])):
            fm = feed_to_md(f.body, f.final)
            if fm:
                md_, n_items, n_full = fm
                notes = [f"RSS/Atom feed with {n_items} entries" + ("" if n_full == n_items else f"; {n_items - n_full} entries carry only a summary")]
                return _result(f.final, "feed", 200, "ok" if n_full == n_items else "partial", md_, notes, title="")
            attempts.append("http: XML that is not a recognisable feed")
        elif ("html" in f.ctype.lower() or "xml" in f.ctype.lower()
              or (not f.ctype and re.search(r"<(html|body|!doctype|p|div)", f.body[:2000], re.I))):
            ex = extract_html(f.body, f.final, f.status, f.cut, fetch_next)
            res = build(f.final, ex, "http", f.status)
            best = res
            if res["verdict"] == "ok": res["reasons"] += [a for a in attempts if "API handler" not in a]; return res
            attempts.append(f"http: {res['verdict']} ({'; '.join(res['reasons'])})")
            if res["gate"] not in ("login", "bot-check", "not-found", "rate-limited") and f.status == 200:
                try: rec = recover_alternates(f, url, log)
                except Exception as e: rec = None; attempts.append(f"alternates error: {type(e).__name__}")
                if rec and words(rec["md"]) > max(res["words"] * 1.3, res["words"] + 80):
                    # rebuild the page around the recovered text (keeps head metadata + JSON-LD so completeness checks still run)
                    ld = "".join(re.findall(r"<script[^>]+application/ld\+json[^>]*>.*?</script>", f.body, re.S | re.I))
                    head = re.search(r"<head[^>]*>.*?</head>", f.body, re.S | re.I)
                    syn = "<html>" + (head.group(0) if head else "") + "<body><article>" + md_to_html(rec["md"]) + "</article>" + ld + "</body></html>"
                    r2b = build(f.final, extract_html(syn, f.final, 200), "http+" + rec["kind"], 200,
                                [f"recovered from the page's public {rec['kind']} version (the normal HTML was {res['verdict']})"])
                    if r2b["verdict"] == "ok": r2b["reasons"] += [a for a in attempts if "API handler" not in a]; return r2b
                    best = r2b if r2b["words"] > best["words"] else best
        elif f.status == 200 and ("markdown" in f.ctype.lower() or (f.ctype.lower().startswith("text/plain") and not re.match(r"\s*[{\[]", f.body))):
            # already readable text (llms.txt, raw .md docs, README, plain text): deliver as-is, no code fence
            tl = re.match(r"\s*#\s+(.+)", f.body)
            return _result(f.final, "http-text", 200, "partial" if f.cut else "ok", f.body.strip(),
                           [f"INCOMPLETE: {f.cut}"] if f.cut else [], title=tl.group(1).strip() if tl else "")
        elif f.status == 200 and ("json" in f.ctype.lower() or "text/plain" in f.ctype.lower()):
            return _result(f.final, "http-raw", f.status, "partial" if f.cut else "ok", "```\n" + f.body + "\n```",
                           [f"INCOMPLETE: {f.cut}"] if f.cut else [])
        else:
            why = ("PDF: download it and read it with a PDF tool (e.g. the pdf skill / Read tool), or open it in Chrome and use get_page_text"
                   if "pdf" in f.ctype.lower() else f"non-HTML response ({f.ctype or 'unknown type'}, HTTP {f.status})")
            attempts.append(f"http: {why}")
            best = _result(f.final, "http", f.status, "failed", "", attempts[:])
        log(attempts[-1])
    if force == "headless":
        f = headless_dump(url)
        if f.err: attempts.append(f"headless: {f.err}")
        else:
            res = build(url, extract_html(f.body, url, 200), "headless", 200)
            if best is None or (res["words"] > best["words"] and res["verdict"] != "failed") or res["verdict"] == "ok":
                best = res
            attempts.append(f"headless: {res['verdict']} ({'; '.join(res['reasons'])})")
        log(attempts[-1])
    if best is None: best = _result(url, "none", 0, "failed", "", [])
    if best["verdict"] == "failed" and h.endswith("reddit.com"):
        best["gate"] = "login"; attempts.append("Reddit refuses anonymous clients (403 / login redirect) and has no public alternative: ask the user to paste the thread text, or read it in their logged-in browser if the browser tool allows reddit.com")
    best["reasons"] = list(dict.fromkeys(best["reasons"] + attempts))
    return best


# ---------- output: cached, chunked, with an explicit end marker (so truncation by any tool is detectable) ----------
CHUNK = 22000

def cache_dir():
    d = os.path.join(os.environ.get("TMPDIR") or "/tmp", "web-reader-cache"); os.makedirs(d, mode=0o700, exist_ok=True); return d

def cache_key(url): return hashlib.sha1(url.encode()).hexdigest()[:10]

def render(res, extras=False):
    head = [f"<!-- web-reader: verdict={res['verdict'].upper()} method={res['method']} http={res['status']} words={res['words']} -->",
            f"**Source:** {res['url']}"]
    if res["title"]: head.append(f"**Title:** {res['title']}")
    if res["author"]: head.append(f"**Author:** {res['author']}")
    if res["date"]: head.append(f"**Published:** {res['date']}")
    head.append(f"**Extraction:** {res['method']} — **{res['verdict'].upper()}**" + (f" (gate: {res['gate']})" if res.get("gate") else ""))
    if res["reasons"]: head.append("**Notes:** " + " | ".join(res["reasons"]))
    if res["verdict"] != "ok":
        head.append("NEXT: " + GATE_NEXT.get(res.get("gate", ""), "use the logged-in browser tier (SKILL.md Step 2): navigate in Chrome, wait, then get_page_text and scripts/extract_dom.js."))
    out = "\n".join(h for h in head if h) + "\n\n---\n\n"
    if res["body"]: out += res["body"].strip() + "\n"
    elif res["verdict"] == "failed": out += "_No page content could be extracted. Do not infer or invent the page's content._\n"
    if res.get("comments"): out += "\n## Comments (best effort)\n\n" + res["comments"].strip() + "\n"
    if res.get("extras"):
        if extras: out += "\n## Page extras (related links / references / footer; lower relevance)\n\n" + res["extras"].strip() + "\n"
        else: out += f"\n*[{words(res['extras'])} words of related-links / references / footer material omitted; add --extras to include]*\n"
    return out

def split_chunks(text, size=CHUNK):
    chunks, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > size:                                   # oversize paragraph: split at a space
            cut = para.rfind(" ", 0, size) or size
            if cur: chunks.append(cur); cur = ""
            chunks.append(para[:cut]); para = para[cut:].lstrip()
        if len(cur) + len(para) + 2 > size and cur: chunks.append(cur); cur = ""
        cur += ("\n\n" if cur else "") + para
    if cur: chunks.append(cur)
    return chunks or [""]

def emit(res, a):
    text = render(res, a.extras)
    k = cache_key(res["url"] if not a.url else a.url)
    path = os.path.join(cache_dir(), k + ".md")
    open(path, "w", encoding="utf-8").write(text); json.dump(res, open(os.path.join(cache_dir(), k + ".json"), "w"), ensure_ascii=False)
    sha = hashlib.sha1(text.encode()).hexdigest()[:8]
    chunks = split_chunks(text, 10**9 if a.no_chunk else CHUNK); K = len(chunks); i = min(max(a.chunk or 1, 1), K)
    out = chunks[i - 1]
    if K > 1: out = f"<!-- web-reader chunk {i}/{K}; full text cached at {path} -->\n" + out
    if i < K: out += f"\n\n<<< CONTINUES: chunk {i} of {K}. NOT the whole page. Next: python3 {os.path.abspath(__file__)} \"{a.url}\" --chunk {i + 1}  (cached, no refetch) >>>"
    else: out += f"\n\n<<< END OF CONTENT: {res['words']} words, {len(text)} chars, sha1:{sha}" + (f", chunk {i}/{K}" if K > 1 else "") + " >>>"
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", nargs="?", help="URL to read")
    ap.add_argument("--html", help="read saved HTML from file ('-' = stdin) instead of fetching; URL used for relative links")
    ap.add_argument("--only", choices=["api", "http", "headless"], help="force a single tier")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of Markdown")
    ap.add_argument("--chunk", type=int, default=0, help="print chunk N of a long result (reuses the cached fetch)")
    ap.add_argument("--no-chunk", action="store_true", help="print everything at once (tool output limits may truncate it!)")
    ap.add_argument("--extras", action="store_true", help="also include related links / references / footer material")
    ap.add_argument("--refetch", action="store_true", help="ignore the cache")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    if a.chunk and a.url and not a.refetch:
        cj = os.path.join(cache_dir(), cache_key(a.url) + ".json")
        if os.path.exists(cj):
            res = json.load(open(cj)); print(emit(res, a)); sys.exit({"ok": 0, "partial": 2, "failed": 3}[res["verdict"]])
    if a.html:
        body = sys.stdin.read() if a.html == "-" else open(a.html, encoding="utf-8", errors="replace").read()
        url = a.url or "file://local"
        res = build(url, extract_html(body, url), "saved-html", 200)
    elif a.url:
        res = read_url(a.url, a.only, (lambda m: print("[web-reader]", m, file=sys.stderr)) if a.verbose else (lambda *_: None))
    else:
        ap.error("give a URL or --html")
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else emit(res, a))
    sys.exit({"ok": 0, "partial": 2, "failed": 3}[res["verdict"]])

if __name__ == "__main__":
    main()
