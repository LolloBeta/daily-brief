"""Contenuto delle pagine interne: una per ogni storia mostrata (prima pagina e pagine di sezione).

Prima si sceglie la fonte (classify.better_lead): per le storie con più testate si scarica anche il testo di
altre `lead_candidates` testate gratuite e, se una è molto più completa (o è l'unica leggibile nel sito), diventa
la fonte principale al posto di quella di default; un editoriale non diventa la fonte di una notizia.
Per paper e report (sezione Dati) il testo è la sintesi del PDF: abstract o punti principali.

Per l'articolo principale di ogni storia, in quest'ordine:
  1. testo completo già presente nel feed (content:encoded): nessuna richiesta in più al sito;
  2. testo estratto dalla pagina dell'articolo (solo articoli gratuiti, rispettando robots.txt; al massimo
     `full_text_max` pagine nuove per giro, le altre al giro successivo);
  3. altrimenti la pagina interna mostra titolo e sommario tradotti e spiega perché il testo non c'è.
Le traduzioni seguono lo stesso ordine di priorità e si fermano al budget di tempo del giro.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .classify import EDITORIAL_THRESHOLD, KIND_LABELS, Profile, news_sections, better_lead, profile_from_text, story_kind
from .fulltext import FullTextFetcher, clean_blocks, page_id
from .models import Article

log = logging.getLogger(__name__)

REASONS = {
    "paywall": "l’articolo è a pagamento: qui trovi titolo e sommario",
    "robots": "il sito chiede ai programmi automatici di non leggere le sue pagine (robots.txt), e lo rispettiamo",
    "http_403": "il sito blocca la lettura automatica delle sue pagine",
    "http_401": "il sito richiede un accesso",
    "http_404": "la pagina non esiste più",
    "short": "la pagina mostra solo un’anteprima (o un banner) al posto del testo",
    "not_html": "il documento è un PDF o un file, non una pagina web",
    "gnews": "la notizia arriva da Google News, che non fornisce il collegamento diretto all’articolo",
    "queued": "il testo verrà scaricato a uno dei prossimi aggiornamenti",
    "error": "il sito non ha risposto",
    "paywall_page": "la pagina è riservata agli abbonati",
    "too_big": "il documento PDF è troppo grande per essere scaricato",
    "pdf_error": "il PDF non è leggibile automaticamente (protetto o scansionato)",
}


def reason_text(code: str) -> str:
    if code in REASONS:
        return REASONS[code]
    if code.startswith("http_"):
        return f"il sito ha risposto con un errore ({code[5:]})"
    return REASONS["error"]


def _blocks_from_content(content: str) -> list[tuple[str, str]]:
    blocks = []
    for para in content.split("\n\n"):
        para = para.strip()
        if para.startswith("## "):
            blocks.append(("h", para[3:].strip()))
        elif para:
            blocks.append(("p", para))
    return blocks


def _fetchable(a: dict, art: Article | None) -> bool:
    return (a.get("access", "free") == "free" and not (art and art.content)
            and "news.google.com" not in a["link"])


def _switch_lead(st: dict, a: dict, art: Article | None) -> None:
    """Rende `a` (uno degli articoli della storia) la fonte principale della storia."""
    from .translate import lang_name

    st.update(headline=a["title"], headline_orig=a.get("title_orig", a["title"]), lang=a.get("lang", ""),
              lang_name=a.get("lang_name") or lang_name(a.get("lang", "")), outlet=a["outlet"], link=a["link"],
              link_tr=a.get("link_tr"), translated=a.get("title") != a.get("title_orig"),
              lead_switched=True)
    if a.get("summary"):
        st["summary"] = a["summary"]
    img = a.get("image") or (art.image if art else None)
    if img:
        st["image"] = img


def _reclassify(st: dict, arts: list[Article], lead: Article | None, profiles: dict[str, Profile], short: int) -> None:
    if lead is None:
        return
    kind, chars, avg = story_kind(arts, lead, profiles, short)
    st.update(kind=kind, kind_label=KIND_LABELS.get(kind or ""), chars=chars, avg_chars=avg)
    for a in st.get("articles", []):
        p = profiles.get(a["link"])
        if p is not None:
            a["chars"], a["editorial"] = p.chars, p.editorial


def build_pages(cfg, conn, translator, stories: list[dict], articles_by_link: dict[str, Article], now: datetime,
                profiles: dict[str, Profile] | None = None) -> dict:
    """stories: storie in ordine di priorità (prima pagina, poi sezioni dal giorno più recente).
    Ritorna {id pagina: vista}. Può cambiare la fonte principale delle storie (dizionari modificati sul posto)."""
    s = cfg.settings
    target = s.display_language
    profiles = dict(profiles or {})
    news = news_sections(cfg)
    fetcher = FullTextFetcher(conn, timeout=s.timeout_seconds, workers=s.max_workers,
                              pdf_max_mb=s.pdf_max_mb, pdf_max_pages=s.pdf_max_pages)
    cutoff = (now - timedelta(days=s.retention_days)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM fulltext WHERE fetched < ?", (cutoff,))

    # 1) cosa scaricare, in ordine di priorità: la fonte di ogni storia, poi altre testate delle storie con più
    #    fonti (per scegliere la più completa). Paper e report: sintesi dal PDF.
    # Ordine: storia per storia (prima pagina, poi archivio dal giorno più recente), la fonte e subito dopo le
    # sue alternative: così il limite di download per giro va prima alle storie in prima pagina.
    wanted, pdf_ok = [], set()
    for st in stories:
        if not st.get("readable"):
            continue
        by_link = {a["link"]: a for a in st.get("articles", [])}
        lead_art = articles_by_link.get(st["link"])
        if st.get("kind") == "analisi" or (lead_art is not None and lead_art.kind == "report"):
            pdf_ok.add(st["link"])
        if _fetchable(by_link.get(st["link"], {"link": st["link"]}), lead_art):
            wanted.append(st["link"])
        if st.get("n_outlets", 1) > 1 and s.lead_candidates > 0:
            from .digest import lead_pool
            pool = [a for a in lead_pool(st.get("articles", []), target)
                    if a["link"] != st["link"] and _fetchable(a, articles_by_link.get(a["link"]))]
            wanted.extend(a["link"] for a in pool[: s.lead_candidates])
    wanted = list(dict.fromkeys(wanted))
    cached = {}
    for l in wanted:
        ft = fetcher._cached(l)
        if ft is not None and l in pdf_ok and ft.status == "not_html":
            fetcher.forget(l)  # prima i PDF non si leggevano: riprova
            ft = None
        cached[l] = ft
    new = [l for l in wanted if cached[l] is None][: s.full_text_max]
    texts = {l: ft for l, ft in cached.items() if ft is not None}
    texts.update(fetcher.fetch(new, pdf_ok) if new else {})
    for l, ft in texts.items():
        art = articles_by_link.get(l)
        if art is None:
            continue
        if ft.ok:
            profiles[l] = profile_from_text(art, "\n\n".join(t for _, t in ft.blocks), "pdf" if ft.fmt == "pdf"
                                            else "ok", news)
        elif l not in profiles:
            profiles[l] = profile_from_text(art, "", ft.status, news)

    # 2) fonte più completa e tipo di storia (breve, approfondimento, commento, analisi)
    switched = 0
    for st in stories:
        arts = [articles_by_link[a["link"]] for a in st.get("articles", []) if a["link"] in articles_by_link]
        if st.get("readable") and st.get("n_outlets", 1) > 1 and arts:
            from .digest import lead_pool
            pool = lead_pool(arts, target)
            default = articles_by_link.get(st["link"])
            if pool and default is not None and default in pool:
                best = better_lead(default, pool, profiles)
                if best is not default:
                    a = next(x for x in st["articles"] if x["link"] == best.link)
                    _switch_lead(st, a, best)
                    switched += 1
        _reclassify(st, arts, articles_by_link.get(st["link"]), profiles, s.short_story_chars)
        lead_p = profiles.get(st["link"])
        if lead_p is not None and lead_p.status == "paywall_page":
            st["_drop"] = True  # contenuto per abbonati e nessun'altra fonte leggibile: si scarta
    if switched:
        log.info("Fonte principale cambiata in %d storie (testo più completo o leggibile nel sito)", switched)

    uniq: dict[str, dict] = {}
    for st in stories:
        uniq.setdefault(st["link"], st)

    # 2) una vista per storia
    pages: dict[str, dict] = {}
    stats = {"feed": 0, "page": 0, "summary": 0}
    for link, st in uniq.items():
        art = articles_by_link.get(link)
        blocks, source, reason, image = [], None, None, None
        if not st.get("readable"):
            reason = "paywall"
        elif art and art.content:
            blocks, source = _blocks_from_content(art.content), "feed"
        elif "news.google.com" in link:
            reason = "gnews"
        elif link in texts:
            ft = texts[link]
            if ft.ok:
                blocks, source, image = ft.blocks, "pdf" if ft.fmt == "pdf" else "page", ft.image
            else:
                reason = ft.status
        else:
            reason = "queued"
        if blocks:
            blocks = clean_blocks(blocks, st.get("headline_orig") or "")
            if sum(len(t) for _, t in blocks) < 300:
                blocks, source, reason = [], None, "short"
        pdf_pages = texts[link].pages if source == "pdf" else None
        pages[page_id(link)] = {"mode": "full" if blocks else "summary", "source": source, "reason": reason,
                                "blocks": blocks, "blocks_tr": None, "image": image, "pdf_pages": pdf_pages}
        stats["summary" if not blocks else source] = stats.get("summary" if not blocks else source, 0) + 1

    # 3) traduzione dei testi, nello stesso ordine di priorità (si ferma al budget di tempo)
    if translator is not None:
        for link, st in uniq.items():
            view = pages[page_id(link)]
            lang = st.get("lang") or ""
            if view["blocks"] and lang and lang != target:
                view["blocks_tr"] = translator.translate([t for _, t in view["blocks"]], lang, target)
    log.info("Pagine interne: %d (testo dal feed %d, dalla pagina %d, sintesi da PDF %d, solo sommario %d)",
             len(pages), stats["feed"], stats["page"], stats.get("pdf", 0), stats["summary"])
    kinds: dict[str, int] = {}
    for st in uniq.values():
        kinds[st.get("kind") or "—"] = kinds.get(st.get("kind") or "—", 0) + 1
    log.info("Tipi di storia: %s", kinds)
    scores = sorted(float(p.why[7:-1]) for p in profiles.values() if p.why.startswith("testo ("))
    if scores:
        q = lambda f: scores[min(len(scores) - 1, int(f * len(scores)))]  # noqa: E731
        log.info("Punteggio editoriale su %d testi: p10 %.0f · mediana %.0f · p90 %.0f · editoriali %d "
                 "(soglia %.0f; di cui da indirizzo/titolo %d)", len(scores), q(.1), q(.5), q(.9),
                 sum(p.editorial for p in profiles.values()), EDITORIAL_THRESHOLD,
                 sum(p.editorial and p.why in ("indirizzo", "titolo") for p in profiles.values()))
    return pages
