#!/usr/bin/env python3
"""The multilingual gate-prompt list must be identical in Python (webread.py) and the Chrome extractor (extract_dom.js),
and both must match the same sample phrases (and not match ordinary prose)."""
import json, os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__)); S = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, S); import webread as w
js = open(os.path.join(S, "extract_dom.js"), encoding="utf-8").read()
m = re.search(r"const GATE_PATTERNS = (\[.*?\]);", js, re.S)
ok = True
def check(c, msg):
    global ok; print(("pass  " if c else "FAIL  ") + msg); ok &= bool(c)
js_list = json.loads(m.group(1)); py_list = json.load(open(os.path.join(S, "gate_patterns.json"), encoding="utf-8"))
check(js_list == py_list, f"JS and Python gate pattern lists identical ({len(py_list)} patterns)")
YES = ["Il vous reste 84.71% de cet article à lire. La suite est réservée aux abonnés.", "Weiterlesen mit SPIEGEL+", "Subscribe to continue reading",
       "Already a subscriber? Sign in", "Suscríbete para seguir leyendo", "Abbonati per continuare a leggere", "Assine para continuar lendo",
       "Lees verder met Premium", "You have 0 free articles left", "This content is for subscribers only", "Logga in för att läsa vidare"]
NO = ["The committee will meet on Tuesday to discuss the budget for next year.", "He walked home slowly, thinking about what she had said.", "Python lists are mutable sequences."]
res = subprocess.run(["node", "-e", "const p=JSON.parse(process.argv[1]);const re=new RegExp(p.pats.join('|'),'i');console.log(JSON.stringify([...p.yes,...p.no].map(x=>re.test(x))))", json.dumps(dict(pats=js_list, yes=YES, no=NO))], capture_output=True, text=True)
jsres = json.loads(res.stdout)
for i, t in enumerate(YES + NO):
    expected = i < len(YES)
    check(bool(w.GATE_PROMPT.search(t)) == expected and jsres[i] == expected, f"{'matches' if expected else 'ignores '} [{'py+js'}] {t[:60]}")
print("ALL PASS" if ok else "FAILURES"); sys.exit(0 if ok else 1)
