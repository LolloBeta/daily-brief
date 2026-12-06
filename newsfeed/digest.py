"""Costruzione del digest giornaliero (struttura JSON, indipendente dalla presentazione).

Passi:
  1. filtro per finestra temporale e parole escluse;
  2. titoli non inglesi → inglese (solo per il raggruppamento);
  3. raggruppamento in storie e ranking (cluster.py), scartando le storie "solo titolo" con titolo teaser;
  4. per ogni storia: leggibile o solo titolo, quale articolo linkare, traduzione nella lingua di lettura.
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .cluster import Story, build_stories, tokenize
from .models import Article, Config
from .translate import Translator, lang_name, translated_link

log = logging.getLogger(__name__)

ACCESS_RANK = {"free": 0, "unknown": 1, "partial": 2, "paywall": 3}
# inizi tipici dei titoli che invitano a cliccare senza dire la notizia (in inglese: si applica al titolo
# originale se inglese, altrimenti alla sua traduzione inglese)
_TEASER = re.compile(
    r"^(why|how|what|who|when|where|which|whose|is|are|was|were|can|could|should|will|would|does|do|did|has|have|"
    r"here'?s|here is|inside|the case for|opinion|podcast|video|watch|listen|quiz|letters?|live|explainer|review|"
    r"analysis|comment|newsletter|in pictures|photos?|the week|the big)\b[\s:,-]",
    re.I,
)


def is_informative(title: str) -> bool:
    """Il titolo da solo dice la notizia? No se è una domanda, un teaser ("Why…", "How…", "Inside…") o troppo corto."""
    t = (title or "").strip().strip("\"'“”«»")
    if not t or t.endswith("?") or _TEASER.match(t + " "):
        return False
    return len(tokenize(t)) >= 4


def _filter(articles: list[Article], keywords: list[str]) -> list[Article]:
    kws = [k.lower() for k in keywords if k.strip()]
    if not kws:
        return articles
    return [a for a in articles if not any(k in a.title.lower() for k in kws)]


def _readable(st: Story) -> bool:
    return any(a.access == "free" for a in st.articles)


def _lead(st: Story, display: str) -> Article:
    """Articolo da mostrare e linkare: per le storie leggibili il migliore gratuito (preferendo la lingua di
    lettura, poi l'inglese); per quelle solo titolo il titolo più informativo."""
    def lang_pref(a):
        return 2 if a.lang == display else 1 if a.lang in ("en", "") else 0

    if _readable(st):
        pool = [a for a in st.articles if a.access == "free"]
        return max(pool, key=lambda a: (a.role == "news", lang_pref(a), a.weight, -a.published.timestamp()))
    return max(st.articles, key=lambda a: (is_informative(a.title_en or a.title),
                                           len(tokenize(a.title_en or a.title)) >= 6, lang_pref(a), a.weight))


def _link_tr(a: Article, cfg: Config) -> str | None:
    s = cfg.settings
    if (not s.translate_links or a.access != "free" or not a.lang or a.lang == s.display_language
            or a.lang in s.keep_original_links_for or "news.google.com" in a.link):
        return None
    return translated_link(a.link, a.lang, s.display_language)


def _pivot_titles(articles: list[Article], tr: Translator) -> None:
    by_lang: dict[str, list[Article]] = defaultdict(list)
    for a in articles:
        if a.lang and a.lang != "en":
            by_lang[a.lang].append(a)
    for lang, arts in by_lang.items():
        res = tr.translate([a.title for a in arts], lang, "en")
        for a, t in zip(arts, res):
            a.title_en = t


def _translate_display(stories: list[tuple[Story, Article]], cfg: Config, tr: Translator | None) -> dict:
    """Ritorna {(lang, testo): traduzione} per titoli e sommari da mostrare."""
    target = cfg.settings.display_language
    want: dict[tuple[str, bool], set[str]] = defaultdict(set)  # (lingua, alta qualità) -> testi
    pivot: dict[str, str] = {}  # testo originale -> traduzione inglese già nota
    for st, lead in stories:
        for a in st.articles[:40]:
            if a.lang and a.lang != target:
                want[(a.lang, a is lead)].add(a.title)
                if a.title_en:
                    pivot[a.title] = a.title_en
        if lead.summary and lead.lang and lead.lang != target:
            want[(lead.lang, True)].add(lead.summary)
    out: dict[tuple[str, str], str] = {}
    if tr is None:
        return out
    for (lang, quality), texts in want.items():
        texts = sorted(texts)
        if quality and tr.deepl:
            res = tr.translate(texts, lang, target, prefer_quality=True)
        elif lang != "en" and all(t in pivot for t in texts):
            # riusa la traduzione inglese già fatta per il raggruppamento: un passaggio in meno
            res = tr.translate([pivot[t] for t in texts], "en", target)
        else:
            res = tr.translate(texts, lang, target)
        for t, r in zip(texts, res):
            if r:
                out[(lang, t)] = r
    return out


def _story_to_dict(st: Story, lead: Article, cfg: Config, tl: dict) -> dict:
    target = cfg.settings.display_language

    def show(a: Article, text: str) -> str:
        return tl.get((a.lang, text), text) if a.lang and a.lang != target else text

    readable = _readable(st)
    best_access = min((a.access for a in st.articles), key=lambda x: ACCESS_RANK.get(x, 9))
    summary_src = lead if lead.summary else next((a for a in st.articles if a.summary), lead)
    return {
        "headline": show(lead, lead.title),
        "headline_orig": lead.title,
        "lang": lead.lang,
        "lang_name": lang_name(lead.lang),
        "translated": bool(lead.lang and lead.lang != target and (lead.lang, lead.title) in tl),
        "outlet": lead.outlet,
        "link": lead.link,
        "link_tr": _link_tr(lead, cfg) if readable else None,
        "readable": readable,
        "access": best_access,
        "image": (st.image if lead.image is None else lead.image) if cfg.settings.show_images else None,
        "summary": show(summary_src, summary_src.summary) if summary_src.summary else "",
        "score": round(st.score, 3),
        "n_outlets": len(st.outlets),
        "first_published": st.first_published.isoformat(),
        "last_published": st.last_published.isoformat(),
        "articles": [
            {"source": a.source, "outlet": a.outlet, "title": show(a, a.title), "title_orig": a.title,
             "lang": a.lang, "lang_name": lang_name(a.lang), "access": a.access, "paywall": a.access != "free",
             "link": a.link, "link_tr": _link_tr(a, cfg), "published": a.published.isoformat()}
            for a in st.articles[:40]
        ],
    }


def build_digest(cfg: Config, articles: list[Article], failed_sources: list[dict], now: datetime | None = None,
                 translator: Translator | None = None) -> dict:
    s = cfg.settings
    now = now or datetime.now(timezone.utc)
    known = set(cfg.section_ids())
    # ogni sezione ha la sua finestra (es. analisi 72 h, notizie 30 h)
    articles = [a for a in articles if a.section in known and a.published
                and a.published >= now - timedelta(hours=cfg.window(a.section))]
    articles = _filter(articles, s.exclude_keywords)

    if translator is not None:
        _pivot_titles(articles, translator)

    def keep(st: Story) -> bool:
        # storie leggibili: sempre; solo titolo: solo se almeno un titolo dice la notizia da solo
        return (not s.hide_teaser_titles or _readable(st)
                or any(is_informative(a.title_en or a.title) for a in st.articles))

    by_section = build_stories(
        articles, cfg.sections, now,
        threshold=s.similarity_threshold,
        half_life_hours=s.half_life_hours,
        max_per_section={sid: cfg.max_stories(sid) for sid in known},
        coherence=s.cluster_coherence,
        keep=keep,
    )
    leads = {id(st): _lead(st, s.display_language) for v in by_section.values() for st in v}
    pairs = [(st, leads[id(st)]) for v in by_section.values() for st in v]
    tl = _translate_display(pairs, cfg, translator) if s.translate else {}

    local = now.astimezone(ZoneInfo(s.timezone))
    stats_tr = dict(translator.stats, unavailable=translator.unavailable) if translator else None
    return {
        "date": local.date().isoformat(),
        "generated_at": now.isoformat(timespec="seconds"),
        "timezone": s.timezone,
        "window_hours": s.window_hours,
        "display_language": s.display_language,
        "stats": {
            "articles": len(articles),
            "outlets": len({a.outlet for a in articles}),
            "languages": sorted({a.lang for a in articles if a.lang}),
            "sources_ok": len(cfg.sources) - len(failed_sources),
            "sources_configured": len(cfg.sources),
            "stories_shown": sum(len(v) for v in by_section.values()),
            "readable": sum(_readable(st) for v in by_section.values() for st in v),
            "failed_sources": failed_sources,
            "translation": stats_tr,
        },
        "sidebar_section": s.sidebar_section,
        "sections": [
            {"id": sec.id, "title": sec.title, "rank": sec.rank, "window_hours": cfg.window(sec.id),
             "stories": [_story_to_dict(st, leads[id(st)], cfg, tl) for st in by_section[sec.id]]}
            for sec in cfg.sections
        ],
    }


def save_digest(digest: dict, archive_dir: Path) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    path = archive_dir / f"{digest['date']}.json"
    path.write_text(json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_digests(archive_dir: Path) -> list[dict]:
    """Tutti i digest archiviati, dal più recente."""
    if not archive_dir.exists():
        return []
    files = sorted(archive_dir.glob("????-??-??.json"), reverse=True)
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]
