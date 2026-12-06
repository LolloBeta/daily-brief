"""Generazione del sito statico (HTML) e del feed Atom a partire dai digest archiviati.

Layout "da quotidiano":
  - masthead centrato con testata, data e menu delle sezioni in maiuscoletto;
  - prima pagina: storia d'apertura (grande), due storie di spalla, colonna "In breve";
  - striscia "Ultime ore" con orario in evidenza;
  - una sezione per area: 4 schede con immagine + elenco a due colonne;
  - sezione istituzioni come elenco cronologico.
Ogni storia compare una sola volta nella pagina.
"""
from __future__ import annotations

import json
import shutil
from datetime import date, datetime
from html import escape
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

from .models import Config
from .translate import from_lang

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre"]
N_FRONT, N_BRIEF, N_LATEST, N_CARDS, N_SIDE_INST = 3, 6, 4, 4, 4

STATIC = Path(__file__).parent / "static"


def _font_faces(prefix: str) -> str:
    """Font incluse nel sito (SIL Open Font License): nessuna richiesta a servizi esterni."""
    f = f"{prefix}fonts/"
    css = (f'@font-face{{font-family:"Source Serif 4";font-style:normal;font-weight:200 900;font-display:swap;'
           f'src:url({f}source-serif-4-latin-opsz-normal.woff2) format("woff2")}}'
           f'@font-face{{font-family:"Source Serif 4";font-style:italic;font-weight:200 900;font-display:swap;'
           f'src:url({f}source-serif-4-latin-opsz-italic.woff2) format("woff2")}}')
    for w in (400, 500, 600, 700):
        css += (f'@font-face{{font-family:"Libre Franklin";font-style:normal;font-weight:{w};font-display:swap;'
                f'src:url({f}libre-franklin-latin-{w}-normal.woff2) format("woff2")}}')
    return css

CSS = """
:root{
  --paper:#ffffff;--ink:#111111;--ink2:#2b2b2b;--muted:#6e6e6e;--rule:#dcdcdc;--strong:#111111;
  --red:#d0161c;--soft:#f4f4f2;--img:#ecebe7;
  --serif:"Source Serif 4","Iowan Old Style",Georgia,"Times New Roman",serif;
  --sans:"Libre Franklin","Helvetica Neue",Arial,sans-serif;
}
@media (prefers-color-scheme:dark){:root{
  --paper:#121212;--ink:#f0efea;--ink2:#d4d2cc;--muted:#9a978f;--rule:#2e2d2a;--strong:#f0efea;
  --red:#ff4a45;--soft:#1c1c1a;--img:#232320}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font:400 16px/1.5 var(--serif);
     -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
a{color:inherit;text-decoration:none}
.wrap{max-width:1220px;margin:0 auto;padding:0 28px}

/* --- masthead --- */
.topbar{display:flex;justify-content:space-between;align-items:center;font:500 13px/1 var(--sans);
        color:var(--muted);padding:14px 0 0}
.topbar a{margin-left:20px}.topbar a:hover{color:var(--ink)}
.brand{text-align:center;padding:16px 0 12px}
.wordmark{font:700 58px/1 var(--serif);letter-spacing:-.02em;display:inline-block}
.wordmark .dot{color:var(--red)}
.tagline{font:400 13.5px/1.4 var(--sans);color:var(--muted);margin:10px 0 0}
nav.sections{display:flex;justify-content:center;flex-wrap:wrap;gap:6px 30px;padding:14px 0 13px;
             border-top:1px solid var(--rule);border-bottom:1px solid var(--strong)}
nav.sections a{font:600 13.5px/1 var(--sans);text-transform:uppercase;letter-spacing:.06em}
nav.sections a:hover{color:var(--red)}

/* --- elementi comuni --- */
.kicker{display:block;font:500 13.5px/1.2 var(--sans);color:var(--red);margin:0 0 6px}
.meta{display:flex;align-items:center;flex-wrap:wrap;gap:4px 10px;font:400 12.5px/1.3 var(--sans);color:var(--muted);margin-top:10px}
.cov{display:inline-flex;gap:2px;vertical-align:middle}
.cov i{width:5px;height:10px;background:var(--rule)}
.cov i.on{background:var(--red)}
.pw{font:600 10px/1 var(--sans);color:var(--muted);border:1px solid var(--rule);border-radius:2px;padding:2px 3px}
.fig{display:block;aspect-ratio:3/2;background:var(--img);overflow:hidden}
.fig img{width:100%;height:100%;object-fit:cover;display:block;transition:transform .4s ease}
a.fig:hover img{transform:scale(1.02)}
.hl a:hover{text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
.standfirst{font:400 17px/1.45 var(--serif);color:var(--ink2);margin:8px 0 0}
details.src{margin-top:8px;font:400 13px/1.45 var(--sans)}
details.src summary{cursor:pointer;color:var(--muted);font-size:12.5px;list-style:none}
details.src summary::-webkit-details-marker{display:none}
details.src summary::before{content:"+ ";color:var(--red);font-weight:700}
details.src[open] summary::before{content:"– "}
details.src ul{list-style:none;margin:8px 0 0;padding:8px 0 0;border-top:1px solid var(--rule)}
details.src li{margin:0 0 6px;color:var(--ink2)}
details.src li a:hover{text-decoration:underline}
details.src li b{font-weight:600;color:var(--ink)}

/* --- prima pagina --- */
.front{display:grid;grid-template-columns:1.55fr 1.15fr 0.95fr;gap:0;padding:26px 0 30px;border-bottom:1px solid var(--rule)}
.front>div,.front>aside{padding:0 26px}
.front>:first-child{padding-left:0}
.front>:last-child{padding-right:0}
.front>.second{border-left:1px solid var(--rule)}
.front>.side{border-left:1px solid var(--strong)}
.lead .fig{margin-bottom:16px}
.lead h2{font:500 42px/1.08 var(--serif);letter-spacing:-.015em;margin:2px 0 0}
.lead .standfirst{font-size:19px}
.second article{display:grid;grid-template-columns:1fr 38%;grid-template-areas:"head fig" "body body";
                column-gap:18px;padding-bottom:22px;margin-bottom:22px;border-bottom:1px solid var(--rule)}
.second article:last-child{border-bottom:0;margin-bottom:0}
.second article.noimg{grid-template-columns:1fr;grid-template-areas:"head" "body"}
.second .head{grid-area:head}.second .fig{grid-area:fig;align-self:start}.second .body{grid-area:body}
.second h3{font:500 23px/1.16 var(--serif);letter-spacing:-.01em;margin:0}
.second .standfirst{font-size:16px}
.side h4{font:700 17px/1.2 var(--sans);margin:0 0 12px;padding-bottom:10px;border-bottom:1px solid var(--rule)}
.side h4 + ul{margin-bottom:26px}
.side ul{list-style:none;margin:0;padding:0}
.side li{padding:0 0 12px 16px;margin:0 0 12px;border-bottom:1px solid var(--rule);position:relative}
.side li:last-child{border-bottom:0}
.side li::before{content:"";position:absolute;left:0;top:7px;width:7px;height:7px;background:var(--red)}
.side li .k{display:block;font:500 12px/1.2 var(--sans);color:var(--red);margin-bottom:3px}
.side li a{font:600 16.5px/1.28 var(--sans)}
.side li a:hover{text-decoration:underline}
.side li .when{display:block;font:400 12px/1.2 var(--sans);color:var(--muted);margin-top:4px}

/* --- ultime ore --- */
.latest{padding:26px 0 30px;border-bottom:1px solid var(--rule)}
.strip-title{font:700 17px/1 var(--sans);text-transform:uppercase;letter-spacing:.03em;margin:0 0 18px}
.latest-row{display:grid;grid-template-columns:repeat(4,1fr);gap:24px}
.latest-row article{display:grid;grid-template-columns:84px 1fr;gap:12px;align-items:start}
.latest-row article.noimg{grid-template-columns:1fr}
.latest-row .fig{aspect-ratio:1/1.15}
.badge{display:inline-block;font:700 12px/1 var(--sans);color:#fff;background:var(--red);padding:4px 5px;margin-bottom:6px}
.latest-row h3{font:700 16px/1.22 var(--serif);margin:0}

/* --- sezioni --- */
.sec{padding:30px 0 10px}
.sec-title{display:flex;align-items:baseline;justify-content:space-between;border-top:3px solid var(--strong);
           padding-top:10px;margin:0 0 20px}
.sec-title span{font:700 22px/1 var(--sans);text-transform:uppercase;letter-spacing:.02em}
.sec-title small{font:400 13px/1 var(--sans);color:var(--muted)}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:24px;padding-bottom:26px;border-bottom:1px solid var(--rule)}
.cards .fig{margin-bottom:12px}
.cards h3{font:500 21px/1.2 var(--serif);letter-spacing:-.005em;margin:0}
.cards .standfirst{font-size:15.5px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.rows{display:grid;grid-template-columns:1fr 1fr;column-gap:48px}
.rows article{padding:18px 0;border-bottom:1px solid var(--rule)}
.rows h3{font:500 19px/1.25 var(--serif);margin:0}
.rows .standfirst{font-size:15px;margin-top:5px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.timeline{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:1fr 1fr;column-gap:48px}
.timeline li{display:grid;grid-template-columns:86px 1fr;gap:12px;padding:16px 0;border-bottom:1px solid var(--rule)}
.timeline .badge{margin:2px 0 0;white-space:nowrap;align-self:start;justify-self:start}
.timeline h3{font:500 18px/1.3 var(--serif);margin:0}
.src-name{font:500 12.5px/1.2 var(--sans);color:var(--muted);margin-top:5px;display:block}
.act{display:flex;align-items:center;flex-wrap:wrap;gap:4px 10px;margin-top:6px;font:400 12.5px/1.3 var(--sans);color:var(--muted)}
.act a.go{font-weight:600;color:var(--red)}
.act a.go:hover,.act a.orig:hover{text-decoration:underline}
.act a.orig{color:var(--muted);text-decoration:underline;text-underline-offset:2px}
.lg{font:600 9.5px/1 var(--sans);letter-spacing:.04em;color:var(--muted);border:1px solid var(--rule);padding:2px 3px;margin-left:5px;vertical-align:1px}
details.src li .pw{margin-left:4px}
details.src em{font-style:normal;color:var(--muted);font-size:11.5px}
.paywall-block{margin:22px 0 8px;padding:16px 18px 6px;background:var(--soft)}
.paywall-block h4{font:700 14px/1.2 var(--sans);text-transform:uppercase;letter-spacing:.04em;margin:0 0 6px}
.paywall-block h4 small{font:400 12.5px/1.2 var(--sans);text-transform:none;letter-spacing:0;color:var(--muted);margin-left:8px}
.paylist{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:1fr 1fr;column-gap:40px}
.paylist li{display:grid;grid-template-columns:22px 1fr;gap:8px;padding:10px 0;border-bottom:1px solid var(--rule)}
.paylist li:last-child,.paylist li:nth-last-child(2):nth-child(odd){border-bottom:0}
.paylist h3{font:500 16.5px/1.3 var(--serif);margin:0}
.paylist .pw{align-self:start;margin-top:3px;text-align:center}
.side li .pw{margin-right:2px}
.empty{font:italic 400 16px/1.4 var(--serif);color:var(--muted);padding:6px 0 20px}

/* --- aggiornamento --- */
.upd{flex:1;text-align:center}
#refresh{font:600 12px/1 var(--sans);color:var(--red);background:none;border:1px solid var(--red);padding:5px 8px;cursor:pointer}
#refresh:disabled{opacity:.6;cursor:default}
nav.sections a.on{color:var(--red)}
.sec-title small a.all{color:var(--red);font-weight:600}

/* --- pagine di sezione (stile quotidiano) --- */
.sp-title{font:700 46px/1 var(--serif);text-transform:uppercase;letter-spacing:.01em;margin:40px 0 0;padding-bottom:22px;
  border-bottom:1px solid var(--strong)}
.sp-intro{font:400 13.5px/1.4 var(--sans);color:var(--muted);margin:10px 0 0}
.sp-grid{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:56px;padding-top:30px}
.sp-day{font:700 13px/1 var(--sans);text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:10px 0 0;
  padding:14px 0 0}
.sp-row{display:grid;grid-template-columns:minmax(0,1fr) 46%;gap:28px;padding:28px 0;border-bottom:1px solid var(--rule)}
.sp-row.noimg{grid-template-columns:1fr}
.sp-row .kicker{text-transform:uppercase;letter-spacing:.06em;font-weight:600;font-size:12px}
.sp-row h2{font:400 33px/1.18 var(--serif);letter-spacing:-.01em;margin:6px 0 16px}
.sp-row h2 a:hover{text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:4px}
.sp-sum{font:400 15.5px/1.55 var(--sans);color:var(--ink2);margin:0 0 18px}
.sp-by{font:400 13px/1.4 var(--sans);color:var(--muted);margin:0;display:flex;flex-wrap:wrap;gap:4px 14px}
.sp-by b{color:var(--red);font-weight:600}
.sp-row .fig{aspect-ratio:4/3}
.sp-side h4{font:700 17px/1.2 var(--sans);margin:0 0 12px;padding-bottom:10px;border-bottom:1px solid var(--strong)}
.sp-side ol{margin:0 0 30px;padding-left:22px}
.sp-side li{font:500 16px/1.3 var(--serif);margin:0 0 14px}
.sp-side li small{display:block;font:400 12px/1.3 var(--sans);color:var(--muted);margin-top:3px}
.sp-side .others a{display:block;font:600 14px/1 var(--sans);text-transform:uppercase;letter-spacing:.05em;padding:11px 0;
  border-bottom:1px solid var(--rule)}
.pager{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:26px 0;font:600 14px/1 var(--sans)}
.pager a{color:var(--red)}
.pager span{color:var(--muted);font-weight:400}
@media (max-width:1000px){.sp-grid{grid-template-columns:1fr}.sp-side{display:none}}
@media (max-width:720px){.sp-title{font-size:32px}.sp-row{grid-template-columns:1fr;gap:14px}.sp-row .fig{order:-1}
  .sp-row h2{font-size:25px}.upd{display:none}}

/* --- footer --- */
footer{margin-top:40px;padding-bottom:50px;font:400 13px/1.55 var(--sans);color:var(--muted)}
footer .cols{display:grid;grid-template-columns:2fr 1fr;gap:40px;border-top:1px solid var(--strong);padding-top:22px}
footer a{color:var(--ink);text-decoration:underline;text-underline-offset:2px}
footer .wm{font:700 22px/1 var(--serif);color:var(--ink);margin-bottom:10px}

/* --- archivio --- */
.arch{list-style:none;padding:0;margin:26px 0;max-width:760px}
.arch li{display:flex;justify-content:space-between;align-items:baseline;padding:14px 0;border-bottom:1px solid var(--rule)}
.arch a{font:500 21px/1.2 var(--serif)}
.arch a:hover{color:var(--red)}
.arch span{font:400 13px/1 var(--sans);color:var(--muted)}

/* --- responsive --- */
@media (max-width:1100px){
  .front{grid-template-columns:1.4fr 1fr}
  .front>.side{grid-column:1/-1;border-left:0;border-top:1px solid var(--strong);padding:22px 0 0;margin-top:26px;
               display:grid;grid-template-columns:1fr 1fr;column-gap:40px}
  .side h4{grid-column:auto}
  .cards{grid-template-columns:repeat(2,1fr)}
  .latest-row{grid-template-columns:repeat(2,1fr)}
}
@media (max-width:720px){
  .wrap{padding:0 18px}
  .wordmark{font-size:40px}
  nav.sections{justify-content:flex-start;overflow-x:auto;flex-wrap:nowrap;gap:22px;-webkit-overflow-scrolling:touch;
               scrollbar-width:none;-webkit-mask-image:linear-gradient(to right,#000 82%,transparent);mask-image:linear-gradient(to right,#000 82%,transparent)}
  nav.sections a{white-space:nowrap;font-size:12.5px}
  .front{grid-template-columns:1fr}
  .front>div,.front>aside{padding:0}
  .front>.second{border-left:0;border-top:1px solid var(--rule);margin-top:24px;padding-top:22px}
  .front>.side{display:block}
  .lead h2{font-size:32px}
  .second article{grid-template-columns:1fr 38%}
  .second h3{font-size:21px}
  .latest-row,.cards,.rows,.timeline,.paylist{grid-template-columns:1fr}
  .cards{gap:28px}
  footer .cols{grid-template-columns:1fr;gap:18px}
}
"""


# ---------------------------------------------------------------------------------------------
# impostato da render_site: dati del giro per la barra "Aggiornato alle … · Aggiorna ora"
_RUN: dict = {}
MESI_BREVI = ["GEN", "FEB", "MAR", "APR", "MAG", "GIU", "LUG", "AGO", "SET", "OTT", "NOV", "DIC"]


def short_date(iso: str, tz: str) -> str:
    dt = datetime.fromisoformat(iso).astimezone(ZoneInfo(tz))
    return f"{dt.day} {MESI_BREVI[dt.month - 1]} {dt.strftime('%y')}"


def italian_date(d: date) -> str:
    return f"{GIORNI[d.weekday()]} {d.day} {MESI[d.month - 1]} {d.year}"


class _Ctx:
    def __init__(self, d: dict):
        self.tz = ZoneInfo(d["timezone"])
        self.ref = date.fromisoformat(d["date"])

    def time(self, iso: str, with_day: bool = True) -> str:
        dt = datetime.fromisoformat(iso).astimezone(self.tz)
        if dt.date() == self.ref or not with_day:
            return dt.strftime("%H:%M")
        if (self.ref - dt.date()).days == 1:
            return "ieri " + dt.strftime("%H:%M")
        return dt.strftime("%d/%m %H:%M")


def _cov(n: int, cap: int = 8) -> str:
    bars = "".join('<i class="on"></i>' if i < n else "<i></i>" for i in range(cap))
    return f'<span class="cov" title="{n} testate">{bars}</span>'


def _link(url: str, inner: str, cls: str = "") -> str:
    c = f' class="{cls}"' if cls else ""
    return f'<a{c} href="{escape(url)}" target="_blank" rel="noopener">{inner}</a>'


def _href(x: dict) -> str:
    """Link da usare: la pagina interna del sito se c'è, poi la traduzione automatica, poi l'originale."""
    return x.get("_page") or x.get("link_tr") or x["link"]


def _target(x: dict) -> str:
    return "" if x.get("_page") else ' target="_blank" rel="noopener"'


def _orig_tip(x: dict, key_t: str = "headline", key_o: str = "headline_orig") -> str:
    o = x.get(key_o)
    if o and o != x.get(key_t):
        return f'{lang_name_cap(x.get("lang", ""))}: {o}'
    return ""


def lang_name_cap(code: str) -> str:
    from .translate import lang_name
    return f"Originale in {lang_name(code)}" if code else "Originale"


def _hl(st: dict) -> str:
    tip = _orig_tip(st)
    t = f' title="{escape(tip)}"' if tip else ""
    return f'<a href="{escape(_href(st))}"{_target(st)}{t}>{escape(st["headline"])}</a>'


def _fig(st: dict) -> str:
    if not st.get("image"):
        return ""
    img = (f'<img src="{escape(st["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" '
           f'onerror="var a=this.closest(\'article\');if(a)a.classList.add(\'noimg\');this.parentNode.remove()">')
    if st.get("_page"):
        return f'<a class="fig" href="{escape(st["_page"])}">{img}</a>'
    return _link(_href(st), img, "fig")


def _meta(st: dict, ctx: _Ctx) -> str:
    n = st["n_outlets"]
    first, last = ctx.time(st["first_published"]), ctx.time(st["last_published"])
    when = first if first == last else f"{first} → {last}"
    label = "1 testata" if n == 1 else f"{n} testate"
    return f'<div class="meta">{_cov(n)}<span>{label}</span><span>·</span><span>{when}</span></div>'


def _act(st: dict) -> str:
    """Riga d'azione: dove si legge l'articolo, in che lingua, se è tradotto o a pagamento."""
    lang = st.get("lang_name") if st.get("lang") else ""
    if not st.get("readable", True):
        what = "abbonamento" if st.get("access") == "paywall" else "a pagamento o a consumo"
        extra = f" · {escape(lang)}" if lang else ""
        return (f'<div class="act"><span class="pw" title="Articolo {what}">€</span>'
                f'<span>Solo titolo · {escape(st["outlet"])}{extra}</span></div>')
    if st.get("_page"):
        tr = f" · tradotto {escape(from_lang(st['lang']))}" if st.get("lang") not in ("", "it", None) else ""
        return (f'<div class="act"><a class="go" href="{escape(st["_page"])}">Leggi nel sito →</a>'
                f'<span>{escape(st["outlet"])}{tr}{_mins(st)}</span>{_link(st["link"], "originale", "orig")}</div>')
    if st.get("link_tr"):
        return (f'<div class="act">{_link(st["link_tr"], "Leggi in italiano →", "go")}'
                f'<span>{escape(st["outlet"])} · tradotto {escape(from_lang(st.get("lang", "")))}</span>'
                f'{_link(st["link"], "originale", "orig")}</div>')
    return f'<div class="act">{_link(st["link"], "Leggi →", "go")}<span>{escape(st["outlet"])}</span></div>'


def _sources(st: dict) -> str:
    seen, items = set(), []
    for a in st["articles"]:
        if a["link"] in seen:
            continue
        seen.add(a["link"])
        lg = f'<span class="lg" title="{escape(a.get("lang_name", ""))}">{escape(a.get("lang", "").upper())}</span>' if a.get("lang") else ""
        pw = '<span class="pw" title="A pagamento">€</span>' if a.get("paywall") else ""
        tip = _orig_tip(a, "title", "title_orig")
        t = f' title="{escape(tip)}"' if tip else ""
        tr = " · <em>trad.</em>" if a.get("link_tr") else ""
        items.append(f'<li><b>{escape(a["outlet"])}</b>{lg}{pw} — <a href="{escape(_href(a))}"{_target(a)}'
                     f'{t}>{escape(a["title"])}</a>{tr}</li>')
    return f'<details class="src"><summary>Fonti ({len(items)})</summary><ul>{"".join(items)}</ul></details>'


def clip(text: str, limit: int) -> str:
    """Catenaccio: alcuni feed mettono nel sommario mezzo articolo. Si taglia alla fine di una frase entro il
    limite (se la prima frase è già più lunga, all'ultima parola intera, con "…")."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = max(text.rfind(". ", 0, limit), text.rfind("? ", 0, limit), text.rfind("! ", 0, limit))
    if cut >= limit * 0.4:
        return text[:cut + 1]
    sp = text.rfind(" ", 0, limit - 1)
    return text[:sp if sp > 0 else limit - 1].rstrip(",;:") + "…"


def _standfirst(st: dict) -> str:
    return f'<p class="standfirst">{escape(clip(st["summary"], 240))}</p>' if st.get("summary") else ""


def _kicker(st: dict) -> str:
    """Occhiello: tipo (Analisi, Commento, Breve…) e la testata se la storia ha una sola fonte, altrimenti quante
    testate la coprono."""
    base = st["outlet"] if st["n_outlets"] == 1 else f'{st["n_outlets"]} testate'
    return f'{st["kind_label"]} · {base}' if st.get("kind_label") else base


def _sec_kicker(st: dict) -> str:
    return f'{st["_section"]} · {st["kind_label"]}' if st.get("kind_label") else st["_section"]


def _mins(st: dict) -> str:
    from .classify import reading_minutes
    m = reading_minutes(st.get("chars"))
    return f" · {m} min" if m else ""


def _cls(st: dict) -> str:
    return "" if st.get("image") else ' class="noimg"'


def _pw(st: dict) -> str:
    return "" if st.get("readable", True) else '<span class="pw" title="Solo titolo: articolo a pagamento">€</span> '


# --- blocchi ------------------------------------------------------------------------------
def _lead(st: dict, ctx: _Ctx) -> str:
    return (f'<div class="lead"><article{_cls(st)}>{_fig(st)}<span class="kicker">{escape(_sec_kicker(st))}</span>'
            f'<h2 class="hl">{_hl(st)}</h2>{_standfirst(st)}'
            f'{_meta(st, ctx)}{_act(st)}{_sources(st)}</article></div>')


def _second(stories: list[dict], ctx: _Ctx) -> str:
    out = []
    for st in stories:
        out.append(f'<article{_cls(st)}><div class="head"><span class="kicker">{escape(_sec_kicker(st))}</span>'
                   f'<h3 class="hl">{_hl(st)}</h3></div>{_fig(st)}'
                   f'<div class="body">{_standfirst(st)}{_meta(st, ctx)}{_act(st)}{_sources(st)}</div></article>')
    return f'<div class="second">{"".join(out)}</div>'


def _side(brief: list[dict], inst: dict | None, inst_top: list[dict], anchor: bool, ctx: _Ctx) -> str:
    lis = "".join(
        f'<li><span class="k">{escape(st["_section"])} · {st["n_outlets"]} testate</span>'
        f'{_pw(st)}{_hl(st)}</li>' for st in brief
    )
    html_ = f'<div><h4>In breve</h4><ul>{lis}</ul></div>' if brief else ""
    if inst and inst_top:
        lis = "".join(
            f'<li>{_pw(st)}{_hl(st)}'
            f'<span class="when">{escape(st["outlet"])} · {ctx.time(st["last_published"])}</span></li>'
            for st in inst_top
        )
        id_ = f' id="{escape(inst["id"])}"' if anchor else ""
        html_ += f'<div{id_}><h4>{escape(inst["title"])}</h4><ul>{lis}</ul></div>'
    return f'<aside class="side">{html_}</aside>'


def _latest(stories: list[dict], ctx: _Ctx) -> str:
    if not stories:
        return ""
    items = "".join(
        f'<article{_cls(st)}>{_fig(st)}<div><span class="badge">{ctx.time(st["last_published"], with_day=False)}</span>'
        f'<h3 class="hl">{_hl(st)}</h3></div></article>'
        for st in stories
    )
    return f'<section class="latest"><h2 class="strip-title">Ultime ore</h2><div class="latest-row">{items}</div></section>'


def _paylist(stories: list[dict], ctx: _Ctx) -> str:
    """Elenco compatto delle storie leggibili solo nel titolo (articoli a pagamento)."""
    if not stories:
        return ""
    lis = "".join(
        f'<li><span class="pw">€</span><div><h3 class="hl">{_hl(st)}</h3>'
        f'<span class="src-name">{escape(st["outlet"])}{" · " + escape(st["lang_name"]) if st.get("lang") else ""}'
        f' · {st["n_outlets"]} testat{"a" if st["n_outlets"] == 1 else "e"} · {ctx.time(st["last_published"])}</span>'
        f'</div></li>'
        for st in stories
    )
    return (f'<div class="paywall-block"><h4>Solo titolo <small>articoli a pagamento: il titolo dice già la notizia'
            f'</small></h4><ul class="paylist">{lis}</ul></div>')


def _section(sec: dict, stories: list[dict], ctx: _Ctx) -> str:
    readable = [s for s in stories if s.get("readable", True)]
    titles = [s for s in stories if not s.get("readable", True)]
    order = "per copertura" if sec["rank"] == "coverage" else f'più recenti · ultime {sec.get("window_hours", 30):g} ore'
    counts = f"{len(readable)} da leggere" + (f" · {len(titles)} solo titolo" if titles else "")
    more = (f' · <a class="all" href="{_RUN.get("prefix", "")}sezione/{escape(sec["id"])}/index.html">Tutte le notizie →</a>'
            if _RUN.get("sections") else "")
    head = (f'<h2 class="sec-title" id="{escape(sec["id"])}"><span>{escape(sec["title"])}</span>'
            f'<small>{counts} · {order}{more}</small></h2>')
    if not stories:
        return f'<section class="sec">{head}<p class="empty">Nessun’altra notizia in questa sezione.</p></section>'

    if sec["rank"] == "recency":
        lis = "".join(
            f'<li><span class="badge">{ctx.time(st["last_published"])}</span><div>'
            f'<h3 class="hl">{_hl(st)}</h3>'
            f'<span class="src-name">{escape(st["kind_label"] + " · ") if st.get("kind_label") else ""}'
            f'{escape(", ".join(dict.fromkeys(a["outlet"] for a in st["articles"])))}'
            f'{" · " + escape(st["lang_name"]) if st.get("lang") and st.get("lang") != "it" else ""}'
            f'{" · tradotto" if st.get("link_tr") else ""}</span></div></li>'
            for st in readable
        )
        body = f'<ul class="timeline">{lis}</ul>' if readable else ""
        return f'<section class="sec">{head}{body}{_paylist(titles, ctx)}</section>'

    cards, rows = readable[:N_CARDS], readable[N_CARDS:]
    cards_html = "".join(
        f'<article{_cls(st)}>{_fig(st)}<span class="kicker">{escape(_kicker(st))}</span>'
        f'<h3 class="hl">{_hl(st)}</h3>{_standfirst(st)}{_meta(st, ctx)}{_act(st)}{_sources(st)}</article>'
        for st in cards
    )
    rows_html = "".join(
        f'<article><h3 class="hl">{_hl(st)}</h3>{_standfirst(st)}{_meta(st, ctx)}{_act(st)}{_sources(st)}</article>'
        for st in rows
    )
    return (f'<section class="sec">{head}'
            + (f'<div class="cards">{cards_html}</div>' if cards else "")
            + (f'<div class="rows">{rows_html}</div>' if rows else "")
            + _paylist(titles, ctx) + "</section>")


def layout(d: dict) -> dict:
    """Distribuisce le storie tra prima pagina, "In breve", "Ultime ore" e sezioni (ogni storia una volta).
    Apertura, spalla e "Ultime ore" usano solo storie leggibili; "In breve" (solo titoli) anche quelle a pagamento."""
    pool = []
    for sec in d["sections"]:
        for st in sec["stories"]:
            st["_section"], st["_sid"] = sec["title"], sec["id"]
            if sec["rank"] == "coverage":
                pool.append(st)
    pool.sort(key=lambda s: s["score"], reverse=True)
    front = [s for s in pool if s.get("readable", True)][:N_FRONT]
    used = {id(s) for s in front}
    brief = [s for s in pool if id(s) not in used][:N_BRIEF]
    used |= {id(s) for s in brief}
    rest = [s for s in pool if id(s) not in used and s.get("readable", True)]
    latest = sorted(rest, key=lambda s: s["last_published"], reverse=True)[:N_LATEST]
    used |= {id(s) for s in latest}
    side_id = d.get("sidebar_section")
    inst = (next((sec for sec in d["sections"] if sec["id"] == side_id), None) if side_id
            else next((sec for sec in d["sections"] if sec["rank"] == "recency"), None))
    inst_top = inst["stories"][:N_SIDE_INST] if inst and front else []
    used |= {id(s) for s in inst_top}
    sections = [(sec, [s for s in sec["stories"] if id(s) not in used]) for sec in d["sections"]]
    return {"front": front, "brief": brief, "latest": latest, "inst": inst, "inst_top": inst_top, "sections": sections}


# --- pagine -------------------------------------------------------------------------------
def _wordmark(title: str) -> str:
    return f'{escape(title)}<span class="dot">.</span>'


def _page(title: str, body: str, feed_href: str, prefix: str = "") -> str:
    return (
        '<!DOCTYPE html><html lang="it"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(title)}</title>'
        f'<link rel="alternate" type="application/atom+xml" title="{escape(title)}" href="{feed_href}">'
        f'<link rel="preload" href="{prefix}fonts/source-serif-4-latin-opsz-normal.woff2" as="font" type="font/woff2" crossorigin>'
        f'<style>{_font_faces(prefix)}{CSS}</style></head><body>{body}</body></html>'
    )


def _masthead(cfg: Config, d: dict | None, prefix: str, nav: str = "") -> str:
    day = italian_date(date.fromisoformat(d["date"])).capitalize() if d else ""
    tagline = ""
    if d:
        s = d["stats"]
        gen = datetime.fromisoformat(d["generated_at"]).astimezone(ZoneInfo(d["timezone"])).strftime("%H:%M")
        tagline = (f'<p class="tagline">{s["articles"]} articoli da {s["outlets"]} testate nelle ultime '
                   f'{d["window_hours"]:g} ore → {s["stories_shown"]} storie · aggiornato alle {gen}</p>')
    upd = ""
    if _RUN.get("generated_at"):
        gen = datetime.fromisoformat(_RUN["generated_at"]).astimezone(ZoneInfo(_RUN["timezone"]))
        cfg_json = escape(json.dumps({"repo": _RUN.get("repo", ""), "token": _RUN.get("token", "")}))
        btn = (f'<button id="refresh" type="button" data-cfg="{cfg_json}">Aggiorna ora</button>'
               if _RUN.get("repo") else "")
        upd = (f'<span class="upd">Aggiornato {gen.strftime("%d/%m alle %H:%M")} · ogni {_RUN.get("hours", 8)} ore'
               f'{" · " + btn if btn else ""}</span>')
        day = day or italian_date(gen.date()).capitalize()
    return (
        f'<header class="wrap"><div class="topbar"><span>{day}</span>{upd}<span>'
        f'<a href="{prefix}archive/index.html">Archivio</a><a href="{prefix}feed.xml">Feed RSS</a></span></div>'
        f'<div class="brand"><a class="wordmark" href="{prefix}index.html">{_wordmark(cfg.settings.site_title)}</a>{tagline}</div>'
        f'{nav}</header>'
    )


def _footer(cfg: Config, d: dict | None, prefix: str) -> str:
    failed_html = ""
    if d and d["stats"].get("failed_sources"):
        items = ", ".join(f'{escape(f["name"])} <span>({escape(f["error"])})</span>' for f in d["stats"]["failed_sources"])
        failed_html = f"<p><b>Fonti non raggiunte in questo aggiornamento:</b> {items}.</p>"
    return (
        f'<footer class="wrap"><div class="cols"><div><div class="wm">{_wordmark(cfg.settings.site_title)}</div>'
        f'<p>Le storie sono articoli di testate diverse raggruppati per somiglianza del titolo. Ordinamento “per copertura”: '
        f'Σ testate distinte × peso × 0,5<sup>ore dall’ultimo articolo / {cfg.settings.half_life_hours:g}</sup>. '
        f'Le tacche rosse indicano quante testate coprono la storia; “Fonti” elenca i titoli originali.</p>{failed_html}</div>'
        f'<div><p><a href="{prefix}archive/index.html">Archivio dei giorni precedenti</a></p>'
        f'<p><a href="{prefix}feed.xml">Feed RSS/Atom</a></p></div></div></footer>'
    )


def _nav(cfg: Config, prefix: str, active: str = "", anchors: bool = False) -> str:
    """Menu: con le pagine di sezione porta a quelle, altrimenti alle ancore della prima pagina."""
    items = [f'<a href="{prefix}index.html"{" class=on" if active == "home" else ""}>Prima pagina</a>']
    for sec in [x for x in cfg.sections if not x.hidden]:
        href = f'#{sec.id}' if anchors else f'{prefix}sezione/{sec.id}/index.html'
        on = " class=on" if active == sec.id else ""
        items.append(f'<a href="{escape(href)}"{on}>{escape(sec.short or sec.title)}</a>')
    return '<nav class="sections">' + "".join(items) + "</nav>"


def render_digest_page(d: dict, cfg: Config, prefix: str = "") -> str:
    ctx = _Ctx(d)
    lay = layout(d)
    nav = _nav(cfg, prefix, "home", anchors=not _RUN.get("sections"))
    inst, inst_top = lay["inst"], lay["inst_top"]
    # se tutte le notizie istituzionali stanno nella colonna laterale, la sezione in fondo non serve
    inst_in_side_only = bool(inst) and bool(inst_top) and not dict(
        (sec["id"], ss) for sec, ss in lay["sections"]).get(inst["id"])
    main = ""
    if lay["front"]:
        main += (f'<section class="front">{_lead(lay["front"][0], ctx)}{_second(lay["front"][1:], ctx)}'
                 f'{_side(lay["brief"], inst, inst_top, inst_in_side_only, ctx)}</section>')
    main += _latest(lay["latest"], ctx)
    main += "".join(_section(sec, stories, ctx) for sec, stories in lay["sections"]
                    if not (inst_in_side_only and sec is inst))
    body = _masthead(cfg, d, prefix, nav) + f'<main class="wrap">{main}</main>' + _footer(cfg, d, prefix)
    return _page(f'{cfg.settings.site_title} — {d["date"]}', body, f"{prefix}feed.xml", prefix)


def render_archive_index(digests: list[dict], cfg: Config) -> str:
    items = "".join(
        f'<li><a href="{d["date"]}.html">{italian_date(date.fromisoformat(d["date"])).capitalize()}</a>'
        f'<span>{d["stats"]["stories_shown"]} storie · {d["stats"]["articles"]} articoli</span></li>'
        for d in digests
    )
    nav = '<nav class="sections"><a href="../index.html">Oggi</a><a href="index.html">Archivio</a></nav>'
    body = (_masthead(cfg, None, "../", nav)
            + f'<main class="wrap"><h2 class="sec-title" style="margin-top:30px"><span>Archivio</span>'
              f'<small>{len(digests)} giorni</small></h2><ul class="arch">{items}</ul></main>'
            + _footer(cfg, None, "../"))
    return _page(f"{cfg.settings.site_title} — archivio", body, "../feed.xml", "../")


def render_atom(digests: list[dict], cfg: Config) -> str:
    base = cfg.settings.base_url.rstrip("/") + "/" if cfg.settings.base_url else ""
    feed_id = base + "feed.xml" if base else "urn:personal-newsfeed"
    updated = digests[0]["generated_at"] if digests else datetime.now().astimezone().isoformat(timespec="seconds")
    entries = []
    for d in digests[: cfg.settings.feed_entries]:
        link = f"{base}archive/{d['date']}.html"
        title = f"{italian_date(date.fromisoformat(d['date'])).capitalize()} — {d['stats']['stories_shown']} storie"
        content = ""  # i lettori RSS ignorano i CSS: HTML semplice
        for sec in d["sections"]:
            lis = "".join(
                f'<li><a href="{escape(st["link"])}">{escape(st["headline"])}</a> <small>({st["n_outlets"]} testate)</small></li>'
                for st in sec["stories"]
            )
            content += f"<h3>{escape(sec['title'])}</h3><ol>{lis}</ol>"
        entries.append(
            f"<entry><title>{xml_escape(title)}</title><id>urn:personal-newsfeed:digest:{d['date']}</id>"
            f'<link rel="alternate" href="{xml_escape(link)}"/><updated>{d["generated_at"]}</updated>'
            f'<content type="html">{xml_escape(content)}</content></entry>'
        )
    self_link = f'<link rel="self" href="{xml_escape(base)}feed.xml"/>' if base else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>{xml_escape(cfg.settings.site_title)}</title><id>{xml_escape(feed_id)}</id>"
        f"<updated>{updated}</updated>{self_link}<author><name>newsfeed</name></author>"
        + "".join(entries) + "</feed>\n"
    )


# --- pagina articolo ---------------------------------------------------------------------
ART_CSS = """
.art{max-width:780px;margin:0 auto;padding:30px 0 40px}
.art .kicker{text-transform:uppercase;letter-spacing:.06em;font-weight:600;font-size:12.5px}
.art h1{font:500 44px/1.08 var(--serif);letter-spacing:-.015em;margin:4px 0 14px}
.art .catenaccio{font:400 19px/1.5 var(--sans);color:var(--ink2);margin:0 0 18px}
.art .byline{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;font:400 13px/1.4 var(--sans);color:var(--muted);
  padding:12px 0;border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);margin-bottom:22px}
.art .byline b{color:var(--ink);font-weight:600}
.art .byline a{color:var(--ink);text-decoration:underline;text-underline-offset:2px}
.art .lead-img{margin:0 0 6px;aspect-ratio:16/9;background:var(--img);overflow:hidden}
.art .lead-img img{width:100%;height:100%;object-fit:cover;display:block}
.art .caption{font:400 12.5px/1.4 var(--sans);color:var(--muted);margin:0 0 26px}
.art .body p{font:400 19px/1.68 var(--serif);margin:0 0 4px}
.art .body h2{font:600 22px/1.3 var(--serif);margin:30px 0 10px}
.art .para{margin:0 0 18px;position:relative}
.art .ot{position:absolute;left:-46px;top:2px;width:30px;height:30px;border:1px solid var(--rule);border-radius:50%;
  background:var(--paper);color:var(--muted);font:600 13px/1 var(--sans);cursor:pointer;opacity:0;transition:opacity .15s}
.art .para:hover .ot,.art .ot:focus{opacity:1}
.art .ot:hover{color:var(--red);border-color:var(--red)}
.art .orig{font:italic 400 16.5px/1.6 var(--serif);color:var(--muted);border-left:2px solid var(--rule);padding:2px 0 2px 14px;
  margin:6px 0 0}
.art .switch{display:flex;align-items:center;gap:10px;margin:0 0 22px;font:500 13px/1.3 var(--sans);color:var(--muted)}
.art .switch button{font:600 12px/1 var(--sans);letter-spacing:.04em;text-transform:uppercase;color:var(--red);
  background:none;border:1px solid var(--red);padding:7px 10px;cursor:pointer}
.art .switch button[aria-pressed=true]{background:var(--red);color:#fff}
.art .note{font:400 13px/1.55 var(--sans);color:var(--muted);border-top:1px solid var(--strong);margin-top:34px;padding-top:14px}
.art .note a{color:var(--ink);text-decoration:underline}
.art .also{margin-top:22px}
.art .also h3{font:700 13px/1 var(--sans);text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px}
.art .also ul{padding-left:18px}
.art .also li{font:400 15px/1.45 var(--serif);margin:0 0 6px}
@media (max-width:720px){.art h1{font-size:31px}.art .body p{font-size:18px}.art .catenaccio{font-size:17px}}
@media (max-width:900px),(hover:none){.art .ot{display:none}}
"""

TOGGLE_JS = """<script>
document.addEventListener('click',function(e){
  var b=e.target.closest('.ot');
  if(b){var o=b.parentNode.querySelector('.orig');o.hidden=!o.hidden;return;}
  var s=e.target.closest('#allorig');
  if(s){var on=s.getAttribute('aria-pressed')!=='true';s.setAttribute('aria-pressed',on);
    s.textContent=on?'Nascondi originale':'Mostra originale';
    document.querySelectorAll('.art .orig').forEach(function(o){o.hidden=!on;});}
});
if(location.hash){var t=document.getElementById(location.hash.slice(1));if(t)t.scrollIntoView();}</script>"""


def _translated_link_safe(url: str, lang: str, tgt: str) -> str:
    from .translate import translated_link
    return "" if "news.google.com" in url else translated_link(url, lang, tgt)


EXTRA_ART_CSS = """
.art .unavail{background:var(--soft);border-left:3px solid var(--red);padding:14px 18px;margin:0 0 26px;
  font:400 14.5px/1.55 var(--sans);color:var(--ink2)}
.art .unavail b{color:var(--ink)}
.art .unavail a{color:var(--ink);text-decoration:underline;text-underline-offset:2px;margin-right:14px}
.art .also .o{padding:14px 0;border-bottom:1px solid var(--rule)}
.art .also .o h4{font:500 18px/1.3 var(--serif);margin:4px 0 6px}
.art .also .o h4 a:hover{text-decoration:underline}
.art .also .o p{font:400 14.5px/1.5 var(--sans);color:var(--ink2);margin:0}
.art .also .o .src{font:600 12px/1 var(--sans);text-transform:uppercase;letter-spacing:.05em;color:var(--red)}
.art .also .o .src span{color:var(--muted);font-weight:400;text-transform:none;letter-spacing:0;margin-left:6px}
.art .pending{font:400 13px/1.4 var(--sans);color:var(--muted);margin:0 0 18px}
"""


def render_article_page(st: dict, d: dict, view: dict, cfg: Config, pages: dict | None = None) -> str:
    """Pagina interna di una storia, in stile quotidiano: occhiello, titolo, catenaccio, firma, foto, testo.
    Con il testo completo: tradotto, con "Mostra originale". Senza: sommario tradotto e il motivo.
    In fondo, le altre testate con titolo e sommario tradotti (e la loro pagina interna, se esiste)."""
    from .fulltext import page_id
    from .pages import reason_text
    from .translate import lang_name

    ctx = _Ctx(d)
    prefix = "../"
    target = cfg.settings.display_language
    lang = st.get("lang") or ""
    blocks = view.get("blocks") or []
    tr_blocks = view.get("blocks_tr") or []
    foreign = lang not in ("", target)
    translated = foreign and any(tr_blocks)
    when = ctx.time(st["last_published"])
    tr_link = st.get("link_tr") or (_translated_link_safe(st["link"], lang, target) if foreign else "")

    from .classify import reading_minutes
    byline = [f'<span><b>{escape(st["outlet"])}</b></span>', f'<span>{escape(when)}</span>']
    mins = reading_minutes(sum(len(t) for _, t in blocks)) if blocks else None
    if mins and view.get("source") != "pdf":
        byline.append(f'<span>{mins} min di lettura</span>')
    if st.get("n_outlets", 1) > 1:
        byline.append(f'<span>{st["n_outlets"]} testate</span>')
    if translated:
        byline.append(f'<span>Tradotto automaticamente {escape(from_lang(lang))}</span>')
    byline.append(_link(st["link"], f'Originale ({escape(lang_name(lang))}) ↗' if lang else "Originale ↗"))
    if tr_link:
        byline.append(_link(tr_link, "Traduzione Google ↗"))

    image = view.get("image") or st.get("image")
    fig = (f'<div class="lead-img"><img src="{escape(image)}" alt="" referrerpolicy="no-referrer" '
           f'onerror="this.parentNode.remove()"></div><p class="caption">Foto: {escape(st["outlet"])}</p>'
           if image and cfg.settings.show_images else "")

    body, switch = [], ""
    if blocks and view.get("source") == "pdf":
        n = view.get("pdf_pages")
        body.append(f'<div class="unavail"><p><b>Analisi</b> — sintesi estratta automaticamente dal documento PDF'
                    f'{f" ({n} pagine)" if n else ""}: abstract o punti principali, non il testo integrale. '
                    f'{_link(st["link"], "Documento originale ↗")}</p></div>')
    if blocks:
        if foreign and not translated:
            body.append('<p class="pending">Traduzione del testo in arrivo al prossimo aggiornamento: '
                        'per ora il testo è in lingua originale.</p>')
        for i, (kind, text) in enumerate(blocks):
            shown = tr_blocks[i] if translated and i < len(tr_blocks) and tr_blocks[i] else text
            if kind == "h":
                body.append(f"<h2>{escape(shown)}</h2>")
            elif translated and shown != text:
                body.append(f'<div class="para"><button class="ot" type="button" title="Mostra l’originale di questo '
                            f'paragrafo" aria-label="Originale">↔</button><p>{escape(shown)}</p>'
                            f'<p class="orig" lang="{escape(lang)}" hidden>{escape(text)}</p></div>')
            else:
                body.append(f'<div class="para"><p>{escape(shown)}</p></div>')
        if translated:
            switch = (f'<div class="switch"><button id="allorig" type="button" aria-pressed="false">Mostra originale'
                      f'</button><span>Testo {escape(lang_name(lang))} sotto ogni paragrafo</span></div>')
    else:
        why = reason_text(view.get("reason") or "queued")
        links = _link(st["link"], f"Leggi su {escape(st['outlet'])} ↗")
        if tr_link:
            links += _link(tr_link, "Apri tradotto con Google ↗")
        body.append(f'<div class="unavail"><p><b>Testo completo non disponibile nel sito</b>: {escape(why)}.</p>'
                    f'<p>{links}</p></div>')

    others = [a for a in st["articles"] if a["link"] != st["link"]]
    also = ""
    if others:
        items = []
        for a in others[:20]:
            pid = page_id(a["link"])
            href = f"{pid}.html" if pages and pid in pages else (a.get("link_tr") or a["link"])
            tgt = "" if pages and pid in pages else ' target="_blank" rel="noopener"'
            lg = f'<span>{escape(a.get("lang_name", ""))}</span>' if a.get("lang") not in ("", target, None) else ""
            pw = " · €" if a.get("paywall") else ""
            m = reading_minutes(a.get("chars"))
            info = (" · commento" if a.get("editorial") else "") + (f" · {m} min" if m else "")
            lg += f'<span>{escape(info.lstrip(" ·"))}</span>' if info else ""
            items.append(f'<div class="o"><span class="src">{escape(a["outlet"])}{pw}{lg}</span>'
                         f'<h4><a href="{escape(href)}"{tgt}>{escape(a["title"])}</a></h4>'
                         + (f'<p>{escape(a["summary"])}</p>' if a.get("summary") else "") + '</div>')
        n = len(others)
        also = (f'<div class="also"><h3>La stessa storia su {"un’altra fonte" if n == 1 else f"altre {n} fonti"}'
                f'</h3>{"".join(items)}</div>')

    note = (f'<div class="note">Fonte: <b>{escape(st["outlet"])}</b>'
            f'{", in " + escape(lang_name(lang)) if lang else ""} — {_link(st["link"], "articolo originale")}. '
            + ("Testo " + ("dal feed della testata" if view.get("source") == "feed" else
                           "riassunto dal PDF originale" if view.get("source") == "pdf" else
                           "estratto dalla pagina originale")
               + (" e tradotto automaticamente: può contenere errori; per i passaggi importanti usa “Mostra originale”. "
                  if translated else ". ") if blocks else "")
            + (f"Scelta come fonte principale perché è il resoconto più completo fra le {st.get('n_outlets')} "
               "testate che riportano la storia. " if st.get("lead_switched") else "")
            + "Copia privata per uso personale.</div>")

    sid = st.get("_sid", "")
    head_nav = _nav(cfg, prefix, sid)
    kick = st.get("_section", "") + (f' · {st["kind_label"]}' if st.get("kind_label") else "")
    main = (f'<article class="art"><span class="kicker">{escape(kick)}</span>'
            f'<h1>{escape(st["headline"])}</h1>'
            + (f'<p class="catenaccio">{escape(clip(st["summary"], 320))}</p>' if st.get("summary") else "")
            + f'<div class="byline">{"".join(byline)}</div>{fig}{switch}<div class="body">{"".join(body)}</div>'
            + f'{note}{also}</article>')
    html_ = _page(f'{st["headline"]} — {cfg.settings.site_title}',
                  _masthead(cfg, None, prefix, head_nav) + f'<main class="wrap">{main}</main>' + TOGGLE_JS + REFRESH_JS,
                  f"{prefix}feed.xml", prefix)
    return html_.replace("</style>", ART_CSS + EXTRA_ART_CSS + "</style>", 1)


# --- pagine di sezione ---------------------------------------------------------------------
def render_section_page(sec, stories: list[dict], page_no: int, n_pages: int, cfg: Config, top: list[dict]) -> str:
    """Pagina di sezione in stile quotidiano: elenco cronologico (dal più recente), righe con occhiello, titolo,
    catenaccio, firma e foto a destra; a lato le storie più riprese del periodo; paginazione."""
    prefix = "../../"
    tz = cfg.settings.timezone
    rows, last_day = [], None
    for st in stories:
        if st.get("day") != last_day:
            last_day = st.get("day")
            rows.append(f'<h3 class="sp-day">{escape(italian_date(date.fromisoformat(last_day)).capitalize())}</h3>')
        by = [f'di <b>{escape(st["outlet"])}</b>', short_date(st["last_published"], tz)]
        if st.get("n_outlets", 1) > 1:
            by.append(f'{st["n_outlets"]} testate')
        if st.get("lang") not in ("", cfg.settings.display_language, None):
            by.append(f'tradotto {escape(from_lang(st["lang"]))}')
        if not st.get("readable", True):
            by.append("€ solo titolo e sommario")
        fig = _fig(st) if st.get("image") else ""
        cls = "" if fig else ' class="sp-row noimg"'
        rows.append(f'<article{cls or " class=sp-row"}><div><span class="kicker">{escape(_kicker(st))}</span>'
                    f'<h2 class="hl">{_hl(st)}</h2>'
                    + (f'<p class="sp-sum">{escape(clip(st["summary"], 260))}</p>' if st.get("summary") else "")
                    + f'<p class="sp-by">{"".join(f"<span>{x}</span>" for x in by)}</p></div>{fig}</article>')

    def page_href(n: int) -> str:
        return "index.html" if n == 1 else f"p{n}.html"

    pager = '<div class="pager">'
    pager += f'<a href="{page_href(page_no - 1)}">← Più recenti</a>' if page_no > 1 else "<span></span>"
    pager += f'<span>Pagina {page_no} di {n_pages}</span>'
    pager += f'<a href="{page_href(page_no + 1)}">Meno recenti →</a>' if page_no < n_pages else "<span></span>"
    pager += "</div>"

    side = ""
    if top:
        lis = "".join(f'<li>{_hl(st)}<small>{escape(st["outlet"])} · {st["n_outlets"]} testate · '
                      f'{short_date(st["last_published"], tz)}</small></li>' for st in top)
        side += f'<h4>Le più riprese</h4><ol>{lis}</ol>'
    side += '<h4>Altre sezioni</h4><div class="others">' + "".join(
        f'<a href="../{escape(s.id)}/index.html">{escape(s.title)}</a>' for s in cfg.sections if s.id != sec.id and not s.hidden) + "</div>"

    days = cfg.settings.retention_days
    total = _RUN.get("section_counts", {}).get(sec.id, len(stories))
    main = (f'<h1 class="sp-title">{escape(sec.title)}</h1>'
            f'<p class="sp-intro">{total} storie degli ultimi {days} giorni, dalla più recente · '
            f'ogni storia raccoglie gli articoli di tutte le testate che l’hanno riportata</p>'
            f'<div class="sp-grid"><div class="sp-list">{"".join(rows)}{pager}</div>'
            f'<aside class="sp-side">{side}</aside></div>')
    body = _masthead(cfg, None, prefix, _nav(cfg, prefix, sec.id)) + f'<main class="wrap">{main}</main>' \
        + _footer(cfg, None, prefix) + REFRESH_JS
    return _page(f"{sec.title} — {cfg.settings.site_title}", body, f"{prefix}feed.xml", prefix)


REFRESH_JS = """<script>(function(){
var b=document.getElementById('refresh');if(!b)return;var R=JSON.parse(b.getAttribute('data-cfg'));
var wf='https://github.com/'+R.repo+'/actions/workflows/daily-brief.yml';
var api='https://api.github.com/repos/'+R.repo+'/actions';
var H={'Authorization':'Bearer '+R.token,'Accept':'application/vnd.github+json'};
b.addEventListener('click',async function(){
  if(!R.token){window.open(wf,'_blank');return;}
  b.disabled=true;b.textContent='Avvio…';var t0=Date.now();
  try{
    var r=await fetch(api+'/workflows/daily-brief.yml/dispatches',{method:'POST',headers:H,body:JSON.stringify({ref:'main'})});
    if(r.status!==204)throw new Error('HTTP '+r.status);
    b.textContent='In aggiornamento…';
    var poll=async function(){
      try{
        var q=await fetch(api+'/runs?event=workflow_dispatch&per_page=1',{headers:H});var j=await q.json();
        var run=j.workflow_runs&&j.workflow_runs[0];
        if(run&&Date.parse(run.created_at)>t0-120000){
          if(run.status==='completed'){
            if(run.conclusion==='success'){b.textContent='Pronto: ricarico tra un minuto…';
              setTimeout(function(){location.href=location.pathname+'?t='+Date.now();},70000);}
            else{b.textContent='Aggiornamento non riuscito';b.disabled=false;}
            return;}
          b.textContent='In aggiornamento… '+Math.max(1,Math.round((Date.now()-t0)/60000))+' min';}
      }catch(e){}
      setTimeout(poll,30000);};
    setTimeout(poll,20000);
  }catch(e){b.disabled=false;b.textContent='Apri GitHub per aggiornare';window.open(wf,'_blank');}
});})();</script>"""


def _annotate_list(stories: list[dict], pages: dict, prefix: str) -> None:
    """Collega le storie che hanno una pagina interna."""
    from .fulltext import page_id

    for st in stories:
        st.pop("_page", None)
        for a in st["articles"]:
            a.pop("_page", None)
        if page_id(st["link"]) in pages:
            st["_page"] = f'{prefix}a/{page_id(st["link"])}.html'
            for a in st["articles"]:
                if a["link"] == st["link"]:
                    a["_page"] = st["_page"]


def _annotate(d: dict, pages: dict, prefix: str) -> None:
    _annotate_list([st for sec in d["sections"] for st in sec["stories"]], pages, prefix)


def render_site(digests: list[dict], cfg: Config, pages: dict | None = None, locker=None,
                library: dict | None = None, refresh: dict | None = None, access: dict | None = None) -> Path:
    """pages: {id: vista} — pagine interne, generate SOLO se il sito è protetto da password (locker).
    library: {sezione: [storie]} — pagine di sezione degli ultimi giorni (se presente)."""
    from .fulltext import page_id

    pages = (pages or {}) if locker is not None else {}
    lock = locker.lock if locker is not None else (lambda h: h)
    _RUN.clear()
    if digests:
        _RUN.update(generated_at=digests[0]["generated_at"], timezone=digests[0]["timezone"])
    if refresh and refresh.get("repo"):
        _RUN.update(repo=refresh["repo"], token=refresh.get("token", "") if locker is not None else "",
                    hours=refresh.get("hours", 8))
    _RUN["sections"] = bool(library)
    if library:
        _RUN["section_counts"] = {sid: len(v) for sid, v in library.items()}

    out = cfg.site_dir
    if out.exists():
        shutil.rmtree(out)
    (out / "archive").mkdir(parents=True, exist_ok=True)
    shutil.copytree(STATIC / "fonts", out / "fonts", dirs_exist_ok=True)

    def write(path: Path, html_: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # lo script di aggiornamento va in tutte le pagine (lo inseriamo prima di </body>)
        if "</body>" in html_ and REFRESH_JS not in html_:
            html_ = html_.replace("</body>", REFRESH_JS + "</body>", 1)
        if beacon_js and "</body>" in html_:
            html_ = html_.replace("</body>", beacon_js + "</body>", 1)  # registro accessi (dopo lo sblocco)
        path.write_text(lock(html_), encoding="utf-8")

    endpoint = (access or {}).get("endpoint") if locker is not None else None
    from .access import beacon, page_titles, render_access_page
    beacon_js = beacon(endpoint) if endpoint else ""

    by_pid: dict[str, tuple[dict, dict]] = {}  # pagina interna → (storia, contesto)
    if digests:
        _RUN["prefix"] = ""
        _annotate(digests[0], pages, "")
        write(out / "index.html", render_digest_page(digests[0], cfg))
    _RUN["prefix"] = "../"
    for d in digests:
        _annotate(d, pages, "../")
        write(out / "archive" / f"{d['date']}.html", render_digest_page(d, cfg, prefix="../"))
        layout(d)  # assegna _section/_sid usati dalla pagina articolo
        for sec in d["sections"]:
            for st in sec["stories"]:
                if st.get("_page"):
                    by_pid.setdefault(page_id(st["link"]), (st, d))
    write(out / "archive" / "index.html", render_archive_index(digests, cfg))

    if library:
        ctx_d = digests[0] if digests else {"timezone": cfg.settings.timezone, "date": date.today().isoformat()}
        size = cfg.settings.section_page_size
        for sec in [x for x in cfg.sections if not x.hidden]:
            stories = library.get(sec.id, [])
            for st in stories:
                st["_section"], st["_sid"] = sec.title, sec.id
            _annotate_list(stories, pages, "../../")
            top = sorted([s for s in stories if s.get("n_outlets", 1) > 1],
                         key=lambda s: (s["n_outlets"], s["last_published"]), reverse=True)[:6]
            n_pages = max(1, -(-len(stories) // size))
            for n in range(1, n_pages + 1):
                chunk = stories[(n - 1) * size: n * size]
                name = "index.html" if n == 1 else f"p{n}.html"
                write(out / "sezione" / sec.id / name, render_section_page(sec, chunk, n, n_pages, cfg, top))
            for st in stories:
                if st.get("_page"):
                    by_pid.setdefault(page_id(st["link"]), (st, ctx_d))

    for pid, (st, d) in by_pid.items():
        write(out / "a" / f"{pid}.html", render_article_page(st, d, pages[pid], cfg, pages))

    if endpoint:  # pagina riservata degli accessi: nessun segnale da lì
        import sys
        beacon_js, adm = "", render_access_page(cfg, endpoint, page_titles(cfg, digests, library, pages),
                                                sys.modules[__name__])
        write(out / "accessi" / "index.html", adm)

    (out / "feed.xml").write_text(render_atom(digests, cfg), encoding="utf-8")
    if locker is not None:
        (out / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return out
