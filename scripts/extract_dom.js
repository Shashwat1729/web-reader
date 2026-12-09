// web-reader in-page extractor. Run via mcp__claude-in-chrome__javascript_tool AFTER navigating to the page.
// Returns a COMPACT (<1000 chars) JSON diagnostic: {url,verdict(ok|partial|failed),why[],title,author,date,words,wall,overlays,chars}
// and stashes the full result in window.__wr = {markdown, comments, links, verdict, why}.
// It reads the already-rendered DOM and never clicks/dismisses anything. Overlays are ignored, not "defeated".
(() => {
  const txt = (e) => (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
  const OVER = /(^|[-_ ])(cookie|consent|gdpr|onetrust|cmp|modal|overlay|popup|paywall|newsletter|subscribe|signin|sign-in|signup|login|authwall|join-wall|interstitial|backdrop|lightbox|toast|sidebar|promo|advert\w*|breadcrumbs?)($|[-_ ])/i;
  const WALL = /(sign in to (view|continue|see|read)|join (linkedin )?to (view|see|read)|log ?in to (view|continue|see|read)|verify (that )?you are (a )?human|just a moment|enable javascript|access denied|subscribe to (continue|read|unlock)|member-only story|get unlimited access|read the full story|to continue reading|unusual traffic|captcha)/i;
  // multilingual 'the rest is behind a gate' prompts: SAME list as scripts/gate_patterns.json (tests/test_gate_patterns.py checks they match)
  const GATE_PATTERNS = ["subscribe (now )?to (continue|read|unlock|keep reading)", "(continue|keep) reading (with|by|this|the full)", "to continue reading", "sign in to (read|continue|view|see)", "log ?in to (read|continue|view|see)", "already (a )?(subscriber|member)\\??", "rest of (this|the) (article|story)( is)? (for|available to|reserved)", "(read|view|see) the (full|rest of the) (article|story)", "unlock (this|the|full) (article|story|access)", "\\d+ free (articles?|stories) (left|remaining)", "you('ve| have) reached your (free )?(article )?limit", "create (a free )?account to (read|continue|view)", "for (subscribers|members) only", "(subscribers|members)[- ]only", "become a (member|subscriber) to", "\\d{1,3}(?:[.,]\\d+)?\\s?% of (the|this) (article|story) (remains|is left|left)", "il (vous )?reste\\s+\\d+(?:[.,]\\d+)?\\s?%\\s+de (cet|ce) (article|contenu)", "la suite est r[ée]serv[ée]e aux abonn[ée]s", "r[ée]serv[ée] aux abonn[ée]s", "abonnez-vous (pour|afin)", "se connecter pour (lire|continuer)", "weiterlesen mit", "jetzt abonnieren", "nur f[üu]r (abonnenten|mitglieder|digital-abonnenten)", "um (diesen|den) (artikel|beitrag) (weiter)?zu ?lesen", "bezahlschranke|bezahlinhalt", "spiegel\\+", "suscr[ií]b(e|ase|ete) para (seguir|continuar) leyendo", "(contenido|art[ií]culo) (exclusivo|reservado) para (suscriptores|abonados)", "inicia sesi[oó]n para (seguir|continuar|leer)", "abbonati per (continuare|leggere)", "(contenuto|articolo) riservato agli abbonati", "assine para (continuar|ler)", "(conte[uú]do|mat[eé]ria) exclusiv[oa] para assinantes", "lees verder (met|na)", "alleen (voor|toegankelijk voor) abonnees", "logga in f[oö]r att l[aä]sa"];
  const GATE = new RegExp(GATE_PATTERNS.join('|'), 'i');
  const isOverlay = (e) => {
    if (['HTML','BODY','MAIN','ARTICLE'].includes(e.tagName)) return false;
    const r = e.getAttribute('role'); if (r === 'dialog' || r === 'alertdialog' || e.getAttribute('aria-modal') === 'true') return true;
    if (OVER.test((e.className && e.className.baseVal === undefined ? e.className : '') + ' ' + (e.id || ''))) return txt(e).length < 2500;
    return false;
  };
  // 1. overlays are detected on the live DOM, then removed from a clone (the page itself is never modified).
  //    Original and clone are structurally identical, so elements are mapped by their index in document order.
  const all = [...document.body.querySelectorAll('*')];
  const holdsMain = (e) => !!e.querySelector('article,main,[role=main],[itemprop=articleBody]');
  const over = all.filter(e => isOverlay(e) && !holdsMain(e));
  const overText = over.map(txt).join(' ').slice(0, 3000);
  const clone = document.body.cloneNode(true);
  const cloneAll = [...clone.querySelectorAll('*')];
  const gone = new Set(over.map(e => all.indexOf(e)));
  [...gone].forEach(i => { const n = cloneAll[i]; if (n && n.parentNode) n.remove(); });
  // NOT [aria-hidden]: sites set it on the REAL content while a modal is open.
  clone.querySelectorAll('script,style,noscript,svg,nav,footer,aside,form,button,iframe,template,[hidden]').forEach(n => n.remove());
  // 2. pick the main node
  const cands = [...clone.querySelectorAll('article,main,[role=main],[itemprop=articleBody]')];
  const score = (n) => txt(n).length - 2 * [...n.querySelectorAll('a')].reduce((a,x)=>a+txt(x).length,0);
  let main = cands.sort((a,b)=>score(b)-score(a))[0];
  if (!main || txt(main).length < 400) {
    let best=null, bs=0;
    clone.querySelectorAll('div,section,td').forEach(n => {
      const ps=[...n.children].filter(c=>/^(P|LI|BLOCKQUOTE|PRE)$/.test(c.tagName) && txt(c).length>25);
      const s=ps.reduce((a,c)=>a+Math.min(txt(c).length,500),0); if (s>bs) {bs=s; best=n;}
    });
    if (best && (!main || bs > txt(main).length * 0.5)) main = best;
  }
  main = main || clone;
  // 3. to markdown
  const base = location.href;
  // links: drop sign-in/report/redirect links, strip tracking params (also keeps session-ish URLs out of the output)
  const TRACK = /^(utm_.*|trk.*|source|ref|ref_src|fbclid|gclid|mc_.*|_f|session_redirect|guest.*|originalSubdomain|rcm|lipi|li_.*)$/i;
  const clean = (href) => { try { const u = new URL(href, base);
    if (/\/(uas\/|login|signin|signup|authwall|checkpoint)/i.test(u.pathname)) return '';
    [...u.searchParams.keys()].forEach(k => { if (TRACK.test(k)) u.searchParams.delete(k); });
    return u.href.replace(/\?$/, ''); } catch(_) { return ''; } };
  const md = (n) => {
    const out = [];
    const inl = (e) => {
      if (e.nodeType === 3) return e.textContent.replace(/\s+/g,' ');
      if (e.nodeType !== 1) return '';
      const t = e.tagName; if (t === 'BR') return '\n';
      if (t === 'IMG') { const a=(e.getAttribute('alt')||'').trim(); return a.length>3?`[image: ${a}]`:''; }
      const s = [...e.childNodes].map(inl).join('');
      if (!s.trim()) return s;
      if (t === 'A' && e.getAttribute('href') && !/^(javascript:|#)/.test(e.getAttribute('href'))) { const h = clean(e.getAttribute('href')); return h ? `[${s.trim()}](${h})` : s; }
      if (t === 'STRONG' || t === 'B') return `**${s.trim()}** `;
      if (t === 'EM' || t === 'I') return `*${s.trim()}* `;
      if (t === 'CODE') return '`' + s.trim() + '`';
      return s;
    };
    const walk = (e) => {
      for (const c of e.children) {
        const t = c.tagName;
        if (/^H[1-6]$/.test(t)) { const x=inl(c).trim(); if (x) out.push('#'.repeat(+t[1])+' '+x); }
        else if (t === 'P') { const x=inl(c).trim(); if (x) out.push(x); }
        else if (t === 'PRE') out.push('```\n'+c.textContent.trim()+'\n```');
        else if (t === 'BLOCKQUOTE') { const x=inl(c).trim(); if (x) out.push(x.split('\n').map(l=>'> '+l).join('\n')); }
        else if (t === 'UL' || t === 'OL') [...c.children].forEach((li,i)=>{ const x=inl(li).trim(); if (x) out.push((t==='OL'?(i+1)+'.':'-')+' '+x); });
        else if (t === 'TABLE') [...c.querySelectorAll('tr')].forEach(r=>out.push('| '+[...r.children].map(d=>txt(d)).join(' | ')+' |'));
        else if ([...c.children].some(k=>/^(P|H[1-6]|UL|OL|DIV|SECTION|ARTICLE|BLOCKQUOTE|PRE|TABLE)$/.test(k.tagName))) walk(c);
        else { const x=inl(c).trim(); if (x) out.push(x); }
      }
    };
    walk(n); return out.join('\n\n').replace(/\n{3,}/g,'\n\n');
  };
  // ---- segmentation: article body vs comments vs page extras (port of webread.py segment()) ----
  const COMMENT_H = /^(?:(?:top |all |reader )?(?:\d+ )?comments?|leave a (?:reply|comment)|join the discussion|post a comment)$/i;
  const COMMENT_AMBIG_H = /^(?:discussion(?: about.*)?|responses?|replies|conversation|reactions?)$/i;
  const COMMENT_CUES = /\b(reply|like|report|share|upvote|downvote|permalink|\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|points?|karma|copy link|joined)\b|@\w+/gi;
  const EXTRAS_H = /^(?:related(?: articles| posts| stories| content| reading| links| topics| coverage)?|more (?:from|stories|articles|posts|on)\b.*|you (?:might|may) (?:also )?(?:like|enjoy)|recommended(?: for you| reading| articles)?|read (?:next|more|also)|share(?: this.*)?|newsletter|subscribe.*|sign up.*|about the author|ready for more\??|trending.*|popular.*|further reading|see also|references|external links|notes|footnotes|sources|bibliography|categories|tags|citations|more to explore|latest (?:posts|news|articles)|most read|keep reading|up next|advertisement|top stories|editor.?s picks|next article|previous article)$/i;
  const LINK_BULLET = /^\s*(- |\d+\. )?\[[^\]]*\]\([^)]*\)\s*$/;
  const wordsOf = (x) => (x.match(/\w+/g) || []).length;
  const headOf = (p) => { if (p.trim().includes('\n')) return null; const m = /^#{1,6}\s*[*_]*\s*(.+?)\s*[*_]*\s*$/.exec(p); return m ? m[1].replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').trim().toLowerCase().replace(/\s*(\(\d[\d,]*\)|[·•|]\s*\d[\d,]*|\[\d+\])\s*$/, '').trim() : null; };
  const linky = (p) => {
    const lines = p.split('\n').filter(l => l.trim());
    if (lines.length && lines.every(l => LINK_BULLET.test(l))) return true;
    const rest = wordsOf(p.replace(/\[[^\]]*\]\([^)]*\)/g, ' ')), nl = (p.match(/\]\(/g) || []).length;
    if (nl >= 1 && rest <= 5 && !/^(#|>|```|\|)/.test(p.trim())) return true;
    return /(all rights reserved|©|copyright|privacy policy|terms of (use|service)|cookie (policy|settings)|report abuse|code of conduct)/i.test(p) && wordsOf(p) < 40;
  };
  const segment = (md) => {
    let paras = md.split('\n\n'); const wc = paras.map(wordsOf), total = wc.reduce((a, b) => a + b, 0) || 1;
    let cut = null, kind = null, cum = 0;
    for (let i = 0; i < paras.length; i++) {
      const h = headOf(paras[i]);
      if (h && cum >= 120) {
        if (COMMENT_H.test(h)) { cut = i; kind = 'comments'; break; }
        if (COMMENT_AMBIG_H.test(h)) { const sample = paras.slice(i + 1, i + 40).join('\n\n').slice(0, 6000); if ((sample.match(COMMENT_CUES) || []).length >= Math.max(4, Math.floor(wordsOf(sample) / 250))) { cut = i; kind = 'comments'; break; } }
        if (cum >= 0.45 * total && EXTRAS_H.test(h)) { cut = i; kind = 'extras'; break; }
      }
      cum += wc[i];
    }
    let comments = '', extras = '';
    if (cut !== null) { const tail = paras.slice(cut).join('\n\n'); paras = paras.slice(0, cut); if (kind === 'comments') comments = tail; else extras = tail; }
    const moved = [];
    while (paras.length > 3 && (!paras[paras.length - 1].trim() || linky(paras[paras.length - 1]))) moved.push(paras.pop());
    if (moved.length) extras = moved.reverse().join('\n\n') + (extras ? '\n\n' + extras : '');
    return { body: paras.join('\n\n').trim(), comments: comments.trim(), extras: extras.trim() };
  };
  let markdown = md(main);
  const seg = segment(markdown); markdown = seg.body;
  // 4. metadata
  const meta = (...ks) => { for (const k of ks) { const m = document.querySelector(`meta[property="${k}"],meta[name="${k}"],meta[itemprop="${k}"]`); if (m && m.content) return m.content.trim(); } return ''; };
  let ld = []; document.querySelectorAll('script[type="application/ld+json"]').forEach(s => { try { const j = JSON.parse(s.textContent); (Array.isArray(j)?j:[j,...(j['@graph']||[])]).forEach(o=>ld.push(o)); } catch(_){} });
  const post = ld.find(o => o && (o.articleBody || o.text) && /Article|Posting|Tweet/i.test([].concat(o['@type']||[]).join(',')));
  const nm = (v) => Array.isArray(v) ? v.map(nm).join(', ') : (v && v.name) || (typeof v === 'string' ? v : '');
  const words = (s) => (s.match(/\w+/g) || []).length;
  let body = post ? (post.articleBody || post.text) : '';
  if (body && words(body) > 1.5 * words(markdown) + 20) markdown = body;
  if (words(markdown) < 40) { const d = meta('og:description','description'); if (d && !markdown.includes(d)) markdown = (markdown ? markdown + '\n\n' : '') + d + '\n\n*(only the page description was available)*'; }
  // 5. comments (best effort) and links
  let navOnly = false;
  { const lt = [...main.querySelectorAll('a')].reduce((a, x) => a + txt(x).length, 0), mt = txt(main).length || 1; const d = meta('og:description', 'description');
    if (lt / mt > 0.5 && words(markdown) < 400 && d) { markdown = d + '\n\n*(the rendered page is mostly navigation; only the page description/metadata was available)*'; navOnly = true; } }
  const cm = [...document.querySelectorAll('[id*=comment i],[class*=comment i],[class*=reply i],[class*=replies i]')].filter(e=>txt(e).length>80).sort((a,b)=>txt(b).length-txt(a).length)[0];
  let comments = cm ? md(cm.cloneNode(true)) : '';
  if (comments && markdown.includes(comments.slice(0, 200))) comments = '';
  comments = comments || seg.comments;
  const links = [...new Set([...main.querySelectorAll('a[href]')].map(a => clean(a.getAttribute('href'))).filter(h => /^https?:/.test(h)))].slice(0, 60);
  const t = document.querySelector('time[datetime]');
  // wall phrases count only OUTSIDE the article prose (overlays, banners, rest of page) or in its closing paragraphs
  const mainTxt = txt(main), outsideTxt = txt(document.body).replace(mainTxt, ' ');
  const paras = markdown.split('\n\n').filter(x => x.trim());
  const closing = paras.slice(-2).join(' ');
  const wall = (WALL.exec(outsideTxt.slice(0, 20000) + ' ' + overText + ' ' + closing) || GATE.exec(overText) || [''])[0];
  const w = words(markdown), pageWords = words(txt(document.body)), why = [];
  const wc = Math.max(0, ...ld.map(o => parseInt(o && o.wordCount, 10) || 0));
  const gateTail = paras.slice(-2).map(p => (words(p) <= 45 && GATE.exec(p)) || null).find(Boolean);
  const paywalled = ld.some(o => o && (o.isAccessibleForFree === false || String(o.isAccessibleForFree).toLowerCase() === 'false'));
  let verdict = 'ok', high = false;
  if (gateTail) { high = true; why.push(`content ends with a gate prompt ("${gateTail[0]}"): the rest is behind a login/paywall`); }
  if (wc >= 150 && w < 0.7 * wc) { high = true; why.push(`extracted ${w} words but page declares wordCount=${wc}`); }
  if (paywalled) { if (w >= Math.max(400, wc * 0.75)) why.push('page declares paywalled content but the full text was present'); else { high = true; why.push('page declares paywalled content; only the free part is available'); } }
  const lastP = paras.filter(p => !/^(#|```|\||- |> )/.test(p)).slice(-1)[0] || '';
  if (/(\.\.\.|…|\[…\]|read (the )?(full|more|rest)|continue reading)[\s)\]*_]*$/i.test(lastP) && w >= 80) { high = true; why.push(`content ends with a continuation marker: "${lastP.slice(-50)}"`); }
  if (w < 8) { verdict = 'failed'; why.push('almost no text extracted'); }
  else if (wall && w < 400) {
    // sign-in overlay lying ON TOP of real post text that is in the DOM: short posts are legitimate if nothing is cut off
    const wallInBody = WALL.test(markdown) || GATE.test(markdown.slice(-600));
    const collapsed = [...document.querySelectorAll('button,a,span,[role=button]')].filter(e => /^[\s.…]*(see|show|read|view) (more|full|all)\b/i.test(txt(e)) && txt(e).length < 40 && !isOverlay(e) && !e.closest('[role=dialog]')).length;
    const lastPara = (paras.slice(-1)[0] || '').replace(/[\s*_)"'”’\]]+$/, '');
    const endsOk = /[.!?:;。！？)\]"”’]$/.test(lastPara) || /[\u{1F300}-\u{1FAFF}]$/u.test(lastPara);
    if (!wallInBody && w >= 15 && over.length && /sign in|log ?in|join|create (a )?(free )?account/i.test(wall) && !/subscri|premium|member-only|unlock|paywall|abonn/i.test(wall)) {
      if (!collapsed && endsOk && !high) { verdict = 'ok'; why.push('sign-in overlay present, but the whole short post is in the page (nothing cut off)'); }
      else { verdict = 'partial'; why.push('post text under the overlay looks cut off (collapsed see-more or no sentence ending): ' + (collapsed ? collapsed + ' collapsed control(s)' : 'ends mid-sentence')); }
    } else { verdict = w >= 40 ? 'partial' : 'failed'; why.push(`wall text "${wall}" and only ${w} words`); }
  }
  else if (w < 120 && pageWords > 600) { verdict = 'partial'; why.push(`only ${w} of ${pageWords} page words extracted`); }
  else if (w < 15) { verdict = 'partial'; why.push('very short'); }
  if (navOnly) { verdict = 'partial'; why.push('page is mostly navigation; only the description was available'); }
  { const m = /(?<!\d)(\d{1,3})\s*[- ]?(?:min|minute)s?\b[^.]{0,12}\bread/i.exec(txt(document.body).slice(0, 4000)); if (m && +m[1] >= 4 && w < 0.4 * +m[1] * 200) { high = true; why.push(`page says '${m[0]}' (~${+m[1] * 200} words) but only ${w} words were extracted`); } }
  if (high && verdict === 'ok') verdict = 'partial';
  if (wall && verdict === 'ok') why.push(`wall phrase "${wall}" present but full content extracted`);
  // javascript_tool output is truncated at ~1000 chars, so return a compact diagnostic and stash the full result
  // on window.__wr; read slices with e.g. __wr.markdown.slice(0,900) (batch several slices in one browser_batch).
  const clip = (x, n) => (x || '').slice(0, n);
  window.__wr = { markdown, comments, extras: seg.extras, links, verdict, why };
  return JSON.stringify({
    url: clip(clean(location.href) || location.origin + location.pathname, 160), verdict, why: why.map(x => clip(x, 90)),
    title: clip((post && (post.headline||post.name)) || meta('og:title','twitter:title') || document.title, 90),
    author: clip((post && nm(post.author)) || meta('author','article:author','twitter:creator'), 40),
    date: clip((post && post.datePublished) || meta('article:published_time','datePublished','date') || (t && t.getAttribute('datetime')) || '', 25),
    words: w, wall, overlays: over.length, chars: { markdown: markdown.length, comments: comments.length, links: links.length }
  });
})()
