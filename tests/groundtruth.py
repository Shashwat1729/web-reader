#!/usr/bin/env python3
"""Ground-truth completeness evaluation.

For pages where an INDEPENDENT full-text source exists (Wikipedia API plaintext, dev.to API, WordPress REST,
Substack API, full-content Atom/RSS feeds, GitHub README markdown), extract the HTML page with web-reader and measure:
  recall  = share of the reference's word 5-grams found in our body   (how much of the real content we got)
  tail    = the reference's last words appear in our body            (not cut off at the end)
  head    = the reference's first words appear in our body
  noise   = share of OUR 5-grams not in the reference                (nav/related/comments/boilerplate)
and the key honesty metric:  false_ok = verdict said ok while recall < 0.9 or tail missing.

  groundtruth.py --set visible            # fixed, hand-picked pages (used while developing)
  groundtruth.py --set hidden --seed 7    # random pages from live sources; prints AGGREGATES ONLY unless --show
"""
import argparse, json, os, random, re, sys, hashlib, html as htmllib, time
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import webread as w

CACHE = os.path.join(HERE, "cache"); os.makedirs(CACHE, exist_ok=True)

def jget(url, **kw):
    for attempt in range(3):
        f = w.http_get(url, {"Accept": "application/json", "User-Agent": "web-reader-eval/1.0 (extraction test harness)"}, **kw)
        if f.status != 429: break
        time.sleep(2 + 3 * attempt)
    if f.status != 200: return None
    try: return json.loads(f.body)
    except Exception: return None

def html_text(h):
    t = w.parse(h); return w.text_of(t.root, skip_noise=False)

def toks(s): return re.findall(r"\w+", s.lower())
def shingles(t, n=5): return {tuple(t[i:i + n]) for i in range(max(0, len(t) - n + 1))}

def md_plain(s):
    """Strip Markdown syntax from OUR output so link URLs / formatting don't break word n-grams."""
    s = re.sub(r"\[image: [^\]]*\]", " ", s)
    s = re.sub(r"\]\((?:[^()\s]|\([^)]*\))*\)", "]", s)          # ](url) -> ]
    s = re.sub(r"https?://\S+", " ", s)
    return re.sub(r"[\[\]*`>#|]", " ", s)

def sentences(text):
    return [x for x in (t.strip() for t in re.split(r"(?<=[.!?])\s+|\n+", text)) if len(toks(x)) >= 6]

def covered(sentence, gs):
    """A reference sentence counts as present if >=60% of its word 4-grams occur in our output."""
    sh = shingles(toks(sentence), 4)
    return (not sh) or len(sh & gs) / len(sh) >= 0.6

def score(ref, got):
    r, g = toks(ref), toks(md_plain(got))
    if len(r) < 5: return None
    gs4, gs5 = shingles(g, 4), shingles(g, 5); rs5 = shingles(r, 5)
    sents = sentences(ref)
    if not sents: return None
    cov = [covered(x, gs4) for x in sents]
    recall = sum(cov) / len(cov)                       # sentence recall (robust to formatting)
    noise = len(gs5 - rs5) / len(gs5) if gs5 else 1    # share of our 5-grams absent from the reference
    tail = all(cov[-2:]); head = all(cov[:2])          # last / first two reference sentences present
    return dict(recall=round(recall, 3), noise=round(noise, 3), tail=tail, head=head, ref_words=len(r), got_words=len(g),
                missing=len(cov) - sum(cov))

# ---------------- reference providers: each yields dict(id,url,ref,kind) ----------------
def wiki(titles):
    for t in titles:
        d = jget("https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1&format=json&redirects=1&titles=" + w.urllib.request.quote(t))
        if not d: continue
        p = list(d["query"]["pages"].values())[0]
        if p.get("extract"):
            ref = re.sub(r"\n==+ (See also|References|External links|Further reading|Notes|Sources|Bibliography) ==+.*", "", p["extract"], flags=re.S)
            yield dict(id="wiki:" + t, url="https://en.wikipedia.org/wiki/" + t.replace(" ", "_"), ref=ref, kind="wikipedia")

def wiki_random(n, rng):
    d = jget(f"https://en.wikipedia.org/w/api.php?action=query&list=random&rnnamespace=0&rnlimit={n * 3}&format=json&rnstart={rng.random()}")
    titles = [x["title"] for x in (d or {}).get("query", {}).get("random", [])]
    got = 0
    for c in wiki(titles):
        if len(toks(c["ref"])) > 400 and got < n: got += 1; yield c

def devto(n, rng, pages=(1,)):
    arts = []
    for pg in pages:
        x = jget(f"https://dev.to/api/articles?per_page=60&page={pg}&top=7")
        if isinstance(x, list): arts += x
    rng.shuffle(arts); got = 0
    for a in arts:
        if got >= n: break
        d = jget(f"https://dev.to/api/articles/{a['id']}")
        if d and d.get("body_html") and len(toks(html_text(d["body_html"]))) > 300:
            got += 1; yield dict(id=f"devto:{a['id']}", url=d["url"], ref=html_text(d["body_html"]), kind="devto")

def wordpress(base, n, rng):
    d = jget(f"https://{base}/wp-json/wp/v2/posts?per_page=20&_fields=link,content")
    if not isinstance(d, list): return
    rng.shuffle(d); got = 0
    for p in d:
        ref = html_text(p["content"]["rendered"])
        if len(toks(ref)) > 300 and got < n: got += 1; yield dict(id=f"wp:{base}:{hashlib.md5(p['link'].encode()).hexdigest()[:6]}", url=p["link"], ref=ref, kind="wordpress")

def feed(url, n, rng):
    f = w.http_get(url)
    if f.status != 200: return
    import xml.etree.ElementTree as ET
    try: root = ET.fromstring(f.body.encode())
    except Exception: return
    items = []
    for e in root.iter():
        tag = e.tag.split("}")[-1]
        if tag in ("item", "entry"):
            link = None; body = ""
            for c in e:
                t = c.tag.split("}")[-1]
                if t == "link" and c.get("rel") in (None, "alternate") and not re.search(r"/feed/?(atom/?)?$", c.get("href") or (c.text or "")):
                    link = link or c.get("href") or (c.text or "").strip()
                if t in ("encoded", "content") and c.text: body = c.text
            if link and body: items.append((link, body))
    rng.shuffle(items); got = 0
    for link, body in items:
        ref = html_text(body)
        if len(toks(ref)) > 300 and got < n: got += 1; yield dict(id="feed:" + hashlib.md5(link.encode()).hexdigest()[:8], url=link, ref=ref, kind="feed")

def substack(pub, n, rng):
    arch = jget(f"https://{pub}/api/v1/archive?sort=new&limit=12")
    if isinstance(arch, dict): arch = arch.get("posts")
    if not isinstance(arch, list): return
    rng.shuffle(arch); got = 0
    for a in arch:
        if a.get("audience") != "everyone" or got >= n: continue
        d = jget(f"https://{pub}/api/v1/posts/{a['slug']}")
        if d and d.get("body_html") and len(toks(html_text(d["body_html"]))) > 300:
            got += 1; yield dict(id=f"substack:{pub}:{a['slug'][:20]}", url=d.get("canonical_url") or f"https://{pub}/p/{a['slug']}", ref=html_text(d["body_html"]), kind="substack")

def github(repos):
    for r in repos:
        f = w.http_get(f"https://raw.githubusercontent.com/{r}/HEAD/README.md")
        if f.status == 200 and len(toks(f.body)) > 200:
            md = f.body.replace("```", " "); md = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|\[([^\]]*)\]\([^)]*\)", r"\1", md)
            yield dict(id="gh:" + r, url="https://github.com/" + r, ref=re.sub(r"[#*_`>|-]+", " ", md), kind="github")

VIS_WIKI = ["Web scraping", "Hypertext Transfer Protocol", "Python (programming language)", "Alan Turing", "Lisp (programming language)", "Unicode", "Cloudflare", "TCP congestion control"]
VIS_WP = ["techcrunch.com", "blog.mozilla.org", "wordpress.org/news", "www.nasa.gov/blogs" ]
VIS_FEEDS = ["https://simonwillison.net/atom/everything/", "https://jvns.ca/atom.xml", "https://www.joelonsoftware.com/feed/", "https://overreacted.io/rss.xml", "https://blog.codinghorror.com/rss/"]
VIS_SUBSTACK = ["www.astralcodexten.com", "newsletter.pragmaticengineer.com", "www.noahpinion.blog"]
VIS_GH = ["psf/requests", "pallets/flask", "BurntSushi/ripgrep", "junegunn/fzf"]
HID_WP = ["techcrunch.com", "blog.mozilla.org", "wordpress.org/news", "www.nasa.gov/blogs", "thenewstack.io", "www.theregister.com", "krebsonsecurity.com", "www.smashingmagazine.com", "css-tricks.com", "blog.jetbrains.com"]
HID_FEEDS = ["https://www.troyhunt.com/rss/", "https://blog.cloudflare.com/rss/", "https://martinfowler.com/feed.atom", "https://www.schneier.com/feed/atom/", "https://lcamtuf.substack.com/feed", "https://fasterthanli.me/index.xml", "https://matklad.github.io/feed.xml", "https://rachelbythebay.com/w/atom.xml", "https://www.hillelwayne.com/post/index.xml", "https://blog.pragmaticengineer.com/rss/"]
HID_SUBSTACK = ["www.lennysnewsletter.com", "www.oneusefulthing.org", "www.construction-physics.com", "stratechery.com", "thezvi.substack.com", "www.slowboring.com", "www.exponentialview.co", "www.theintrinsicperspective.com"]

def cases(which, seed, per=2):
    cp = os.path.join(CACHE, f"cases_{which}_{seed}.json")
    if os.path.exists(cp): return json.load(open(cp))
    out = _cases(which, seed)
    json.dump(out, open(cp, "w"))
    return out

def _cases(which, seed):
    rng = random.Random(seed); out = []
    if which == "visible":
        out += list(wiki(VIS_WIKI))
        for b in VIS_WP: out += list(wordpress(b, 2, rng))
        for u in VIS_FEEDS: out += list(feed(u, 2, rng))
        for p in VIS_SUBSTACK: out += list(substack(p, 1, rng))
        out += list(devto(8, rng))
    else:
        out += list(wiki_random(8, rng)); out += list(devto(12, rng, pages=(1, 2, 3)))
        for b in rng.sample(HID_WP, 6): out += list(wordpress(b, 2, rng))
        for u in rng.sample(HID_FEEDS, 7): out += list(feed(u, 2, rng))
        for p in rng.sample(HID_SUBSTACK, 4): out += list(substack(p, 1, rng))
    return out

def run(cs, show=True, extractor=None):
    extractor = extractor or (lambda url: w.read_url(url))
    def one(c):
        try: r = extractor(c["url"])
        except Exception as e: r = dict(verdict="CRASH", body="", reasons=[repr(e)], method="crash", words=0)
        # recall counts everything we returned (body + comments + extras); noise is judged on the body alone
        full = r["body"] + "\n\n" + r.get("comments", "") + "\n\n" + r.get("extras", "")
        s = score(c["ref"], full) or {}
        sb = score(c["ref"], r["body"])
        if s and sb: s["noise"] = sb["noise"]
        return c, r, s
    with ThreadPoolExecutor(3) as ex: res = list(ex.map(one, cs))
    n = len(res); complete = false_ok = hard_fail = 0; rec = []; noises = []; by_kind = {}
    rows = []
    for c, r, s in res:
        if not s: continue
        good = s["recall"] >= 0.9 and s["tail"]
        flagged = r["verdict"] != "ok" or any("truncat" in x.lower() or "incomplete" in x.lower() for x in r.get("reasons", []))
        complete += good; rec.append(s["recall"]); noises.append(s["noise"])
        if r["verdict"] == "failed": hard_fail += 1
        if not good and not flagged: false_ok += 1
        k = by_kind.setdefault(c["kind"], [0, 0]); k[0] += 1; k[1] += good
        rows.append((c, r, s, good, flagged))
    m = len(rows)
    print(f"\ncases={m}  complete(recall>=.9 & tail)={complete} ({100*complete/max(m,1):.0f}%)  mean_recall={sum(rec)/max(m,1):.3f}  mean_noise={sum(noises)/max(m,1):.3f}")
    print(f"hard_fail(verdict=failed)={hard_fail}   FALSE_OK (incomplete but not flagged)={false_ok}")
    print("by kind (n, complete):", {k: tuple(v) for k, v in by_kind.items()})
    if show:
        for c, r, s, good, flagged in sorted(rows, key=lambda x: x[2]["recall"]):
            if not good or s["noise"] > 0.35:
                print(f"  {'OK ' if good else 'BAD'} rec={s['recall']:.2f} noise={s['noise']:.2f} tail={int(s['tail'])} head={int(s['head'])} ref={s['ref_words']}w got={s['got_words']}w {r['verdict']}/{r['method']} {'FLAGGED' if flagged else 'unflagged'} {c['url'][:90]}")
    return rows

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--set", default="visible"); ap.add_argument("--seed", type=int, default=1); ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    cs = cases(a.set, a.seed)
    print(f"{len(cs)} reference pages ({a.set}, seed={a.seed})")
    run(cs, show=(a.set == "visible" or a.show))
