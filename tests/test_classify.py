"""Classificazione: report → sezione Dati, editoriali, scelta della fonte più completa, sintesi dai PDF."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from newsfeed import fetch as fetch_mod
from newsfeed.classify import (Profile, better_lead, editorial_score, editorial_signals, route_institutional,
                               story_kind)
from newsfeed.models import Article, Config, Section, Settings
from newsfeed.store import Store

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _a(link, title="Titolo della notizia di oggi", section="istituzioni", source="X", lang="en", **kw):
    return Article(source, kw.pop("outlet", source), section, title, link, kw.pop("summary", ""),
                   kw.pop("published", NOW), lang=lang, **kw)


NEWS_EN = (
    "The central bank raised its main interest rate by a quarter point on Thursday, the governor said at a press "
    "conference. According to the statement, inflation remained above target in October. Officials said the "
    "decision was unanimous and added that further increases were possible. Analysts told Reuters the move had "
    "been expected. The bank reported that wage growth slowed to 4.1 per cent, and the finance ministry "
    "confirmed it would publish new forecasts next week. ") * 6
OPED_EN = (
    "I have watched this central bank for twenty years, and I think it is making a mistake. We should not "
    "pretend that another rate rise will fix a supply problem. What exactly are we trying to achieve? Our "
    "economy needs investment, and policymakers must stop treating every price increase as a demand shock. "
    "It is time we admitted that clearly. My view is simple: we need patience, not more pain. ") * 6
NEWS_IT = (
    "La Banca centrale ha alzato i tassi di un quarto di punto, ha detto il governatore in conferenza stampa. "
    "Secondo il comunicato, l'inflazione resta sopra l'obiettivo. Il ministro ha dichiarato che il governo "
    "presenterà nuove stime e ha aggiunto che i conti sono in ordine. La banca fa sapere che i salari "
    "rallentano, ha spiegato il portavoce. ") * 8
OPED_IT = (
    "Credo che il governo stia sbagliando, e lo dico da anni. Dovrebbe ascoltare chi lavora, ma evidentemente "
    "non lo fa. Noi cittadini cosa possiamo fare? Bisogna cambiare rotta, occorre più coraggio: è tempo di "
    "scelte serie. Il nostro paese non si può permettere altri rinvii, penso. ") * 8


def test_reports_go_to_data_section_and_routine_is_dropped():
    arts = [
        _a("https://www.bankofengland.co.uk/working-paper/2026/dire-straits", "Dire straits: oil shocks"),
        _a("https://www.ecb.europa.eu/press/key/date/2026/html/ecb.sp261204.en.html",
           "Philip R. Lane: The next decade of EU economic governance"),
        _a("https://www.bis.org/x", "Some title of research", source="BIS — Working paper"),
        _a("https://www.istat.it/concorso", "Concorso pubblico a 54 posti di ricercatore", section="dati", lang="it"),
        _a("https://www.federalreserve.gov/orders", "Federal Reserve Board announces approval of application by Bank"),
        _a("https://ec.europa.eu/eurostat/news/1", "Euro area unemployment at 6.3%", section="dati"),
        _a("https://www.oecd.org/x", "Health at a Glance: Asia/Pacific 2026", section="dati"),
        _a("https://www.bancaditalia.it/pubblicazioni/temi-discussione/2026/1", "Temi di discussione n. 1500",
           lang="it"),
    ]
    out = route_institutional(arts, {"istituzioni"}, "dati", ["BIS — Working paper"])
    got = {a.title[:20]: (a.section, a.kind) for a in out}
    assert got["Dire straits: oil sh"] == ("dati", "report")
    assert got["Philip R. Lane: The n"[:20]] == ("dati", "bc")                # discorso: banche centrali, in Dati
    assert got["Some title of resear"] == ("dati", "report")                  # per fonte
    assert got["Euro area unemployme"] == ("dati", "dati")                    # comunicato statistico
    assert got["Health at a Glance: "] == ("dati", "report")
    assert got["Temi di discussione "] == ("dati", "report")
    assert not any("Concorso" in a.title or "approval" in a.title for a in out)
    assert route_institutional(out, {"istituzioni"}, "dati", []) == out      # idempotente


def test_editorial_detection_by_url_title_and_language():
    assert editorial_signals("https://www.ft.com/content/opinion/abc", "Rates", "", "en")[0]
    assert editorial_signals("https://x.test/a", "Opinion: the ECB is wrong", "", "en")[0]
    assert editorial_signals("https://www.repubblica.it/commenti/2026/x", "Tassi", "", "it")[0]
    assert not editorial_signals("https://x.test/a", "ECB raises rates", NEWS_EN, "en")[0]
    assert editorial_signals("https://x.test/a", "Rates", OPED_EN, "en")[0]
    assert not editorial_signals("https://x.test/a", "Tassi", NEWS_IT, "it")[0]
    assert editorial_signals("https://x.test/a", "Tassi", OPED_IT, "it")[0]
    assert editorial_score(NEWS_EN, "en") < 0 < 8 < editorial_score(OPED_EN, "en")
    # citazioni in una cronaca: la prima persona dentro le virgolette non conta
    quoted = ('"We must act now, I think we should cut," the minister said. ' * 40) + NEWS_EN
    assert not editorial_signals("https://x.test/a", "Rates", quoted, "en")[0]
    assert editorial_score("troppo corto", "en") is None and editorial_score(OPED_EN, "zh") is None


def test_better_lead_prefers_longer_readable_non_editorial():
    ansa = _a("https://ansa.it/1", lang="it", outlet="ANSA")
    long_en = _a("https://bbc.test/1", lang="en", outlet="BBC")
    mid_en = _a("https://ap.test/1", lang="en", outlet="AP")
    oped = _a("https://guardian.test/1", lang="en", outlet="Guardian")
    pool = [ansa, long_en, mid_en, oped]
    prof = {ansa.link: Profile(1200, "ok"), long_en.link: Profile(6500, "ok"), mid_en.link: Profile(2000, "ok"),
            oped.link: Profile(12000, "ok", editorial=True)}
    assert better_lead(ansa, pool, prof) is long_en                     # più completa (non l'editoriale)
    prof[ansa.link] = Profile(4500, "ok")
    assert better_lead(ansa, pool, prof) is ansa                        # differenza piccola: resta l'italiano
    prof[ansa.link] = Profile(0, "robots")
    assert better_lead(ansa, [ansa, mid_en], prof) is mid_en           # l'unica leggibile nel sito
    assert better_lead(ansa, pool, {}) is ansa                          # nessuna misura: default


def test_story_kind_from_average_length():
    a1, a2 = _a("https://a.test/1"), _a("https://b.test/1")
    short = {a1.link: Profile(900, "ok"), a2.link: Profile(1500, "ok")}
    assert story_kind([a1, a2], a1, short, 2500)[0] == "breve"
    longp = {a1.link: Profile(7000, "ok"), a2.link: Profile(3000, "ok")}
    kind, chars, avg = story_kind([a1, a2], a1, longp, 2500)
    assert (kind, chars, avg) == ("approfondimento", 7000, 5000)
    assert story_kind([a1], a1, {a1.link: Profile(5000, "ok", editorial=True)}, 2500)[0] == "commento"
    a1.kind = "report"
    assert story_kind([a1], a1, {}, 2500)[0] == "analisi"


class _R:
    def __init__(self, status=200, text="", url="", ctype="text/html", data=b""):
        self.status_code, self.text, self.url, self._data = status, text, url, data
        self.headers = {"Content-Type": ctype, "Content-Length": str(len(data))}

    def iter_content(self, n):
        for i in range(0, len(self._data), n):
            yield self._data[i:i + n]


def _paper_pdf() -> bytes:
    pytest.importorskip("reportlab")
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

    ss = getSampleStyleSheet()
    body = ("We study how disruptions to maritime oil supply propagate to consumer prices. We find that a ten per "
            "cent fall in seaborne supply raises inflation by 0.4 points after a year. ") * 4
    buf = io.BytesIO()

    def footer(c, d):
        c.setFont("Helvetica", 8)
        c.drawString(72, 30, "Staff Working Paper No. 1,142")

    SimpleDocTemplate(buf, pagesize=A4).build(
        [Paragraph("Dire straits", ss["Title"]),
         Paragraph("The views expressed are those of the authors. All rights reserved. ISSN 1749-9135", ss["Normal"]),
         PageBreak(), Paragraph("Abstract", ss["Heading2"]), Paragraph(body, ss["Normal"]),
         Paragraph("JEL classification: E31, Q43. Keywords: oil, inflation.", ss["Normal"]),
         Paragraph("1 Introduction", ss["Heading2"]), Paragraph("Not part of the summary at all. " * 20, ss["Normal"])],
        onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def test_pdf_summary_takes_abstract_only():
    pytest.importorskip("pypdf")
    from newsfeed.fulltext import pdf_summary
    blocks, n = pdf_summary(_paper_pdf())
    text = " ".join(t for _, t in blocks)
    assert n == 2 and text.startswith("We study how disruptions")
    assert "Introduction" not in text and "JEL" not in text and "Staff Working Paper" not in text


def test_report_page_follows_pdf_and_switches_to_longer_source(monkeypatch):
    pytest.importorskip("pypdf")
    pytest.importorskip("trafilatura")
    from newsfeed.fulltext import page_id
    from newsfeed.pages import build_pages

    pdf = _paper_pdf()
    long_html = "<html><body><article>" + "".join(
        f"<p>Paragraph {i} of a long and complete report on the story, with plenty of context and quotes, as the "
        f"minister said in parliament on Thursday according to officials.</p>" for i in range(60)) + \
        "</article></body></html>"
    short_html = ("<html><body><article><p>" + "Breve lancio di agenzia con i fatti essenziali della notizia. " * 12
                  + "</p></article></body></html>")
    card = '<html><body><p>Scheda del paper.</p><a href="/files/wp1142.pdf">PDF</a></body></html>'

    def fake_get(self, url, **kw):
        if url.endswith("/robots.txt"):
            return _R(404)
        if url.endswith(".pdf"):
            return _R(200, "", url, "application/pdf", pdf)
        return _R(200, {"https://ansa.test/1": short_html, "https://bbc.test/1": long_html,
                        "https://boe.test/wp/1142": card}[url], url)

    monkeypatch.setattr(fetch_mod.requests.Session, "get", fake_get)
    cfg = Config(settings=Settings(full_text_max=10, translate=False),
                 sections=[Section("geopolitica", "G"), Section("dati", "D", rank="recency")], sources=[],
                 root=Path("."))
    ansa = _a("https://ansa.test/1", "Titolo ANSA", "geopolitica", lang="it", outlet="ANSA")
    bbc = _a("https://bbc.test/1", "BBC title", "geopolitica", lang="en", outlet="BBC", image="https://img/b.jpg")
    wp = _a("https://boe.test/wp/1142", "Dire straits", "dati", kind="report", outlet="Bank of England")
    arts = {a.link: a for a in (ansa, bbc, wp)}

    def d(a):
        return {"title": a.title, "title_orig": a.title, "outlet": a.outlet, "link": a.link, "lang": a.lang,
                "access": "free", "role": "news", "weight": 1.0, "published": a.published.isoformat(),
                "summary": "Sommario " + a.outlet}

    story = {"link": ansa.link, "headline": "Titolo ANSA", "headline_orig": "Titolo ANSA", "readable": True,
             "lang": "it", "outlet": "ANSA", "n_outlets": 2, "articles": [d(ansa), d(bbc)], "summary": "x"}
    report = {"link": wp.link, "headline": "Dire straits", "headline_orig": "Dire straits", "readable": True,
              "lang": "en", "outlet": "Bank of England", "n_outlets": 1, "articles": [d(wp)], "kind": "analisi"}
    with Store(":memory:") as st:
        pages = build_pages(cfg, st.conn, None, [story, report], arts, NOW)
    assert story["link"] == bbc.link and story["outlet"] == "BBC" and story["lead_switched"]
    assert story["kind"] == "approfondimento" and story["image"] == "https://img/b.jpg"
    assert pages[page_id(bbc.link)]["source"] == "page"
    v = pages[page_id(wp.link)]
    assert v["source"] == "pdf" and v["pdf_pages"] == 2 and v["blocks"][0][1].startswith("We study")
    assert report["kind"] == "analisi"


def test_access_log_pages_only_with_endpoint_and_password(tmp_path):
    from newsfeed.access import NOTICE
    from newsfeed.crypto import PageLocker
    from newsfeed.render import render_site

    cfg = Config(settings=Settings(base_url="https://x.github.io/daily-brief/"), sections=[Section("geopolitica", "G")],
                 sources=[], root=tmp_path)
    digest = {"date": "2026-12-06", "generated_at": NOW.isoformat(), "timezone": "Europe/Rome", "window_hours": 30,
              "display_language": "it", "sidebar_section": None,
              "stats": {"articles": 1, "outlets": 1, "languages": [], "sources_ok": 1, "sources_configured": 1,
                        "stories_shown": 0, "readable": 0, "failed_sources": [], "translation": None},
              "sections": [{"id": "geopolitica", "title": "G", "rank": "coverage", "window_hours": 30, "stories": []}]}
    plain = []
    locker = PageLocker("pw", b"0123456789abcdef", "Daily Brief", notice=NOTICE)
    locker.lock = lambda h, _orig=locker.lock: (plain.append(h), _orig(h))[1]
    out = render_site([digest], cfg, {}, locker, access={"endpoint": "https://reg.example.workers.dev"})
    adm = out / "accessi" / "index.html"
    assert adm.exists() and NOTICE.split(" (")[0] in adm.read_text()       # avviso nella pagina di accesso
    front = next(h for h in plain if "<title>Daily Brief" in h or "Prima pagina" in h)
    assert '"https://reg.example.workers.dev"' in front and "sendBeacon" in front
    admin_html = next(h for h in plain if "Apri il registro" in h)
    assert "sendBeacon" not in admin_html                                  # la pagina riservata non si conta
    # senza password (sito pubblico) niente registro
    out2 = render_site([digest], cfg, {}, None, access={"endpoint": "https://reg.example.workers.dev"})
    assert not (out2 / "accessi").exists() and "sendBeacon" not in (out2 / "index.html").read_text()


def test_sport_filter_and_nllb_unknown_tokens():
    from newsfeed.classify import is_off_topic, sport_score
    from newsfeed.translate import UNK, clean_unk, nllb_normalize

    assert is_off_topic(["Gli Grizzlies seguono gli Spurs e i Celtics superano i Pistons.",
                         "Il Memphis Grizzlies batte il Portland 102-88, sabato, e va in semifinale della NBA."], ["sport"])
    assert is_off_topic(["Inter-Barcellona 2-1, nerazzurri in finale di Champions League", "Gol di Lautaro"], ["sport"])
    for politics in (["Senate passes funding bill 52-48 after final vote", "Victory for the coalition"],
                     ["Saudi Arabia confirmed as 2034 FIFA World Cup host amid human rights concerns"],
                     ["Inflation basket shows food prices up 3-4% this year", "Climate goal missed"],
                     ["EU agrees 20th sanctions package against Russia"]):
        assert not is_off_topic(politics, ["sport"]), (politics, sport_score(politics))
    assert not is_off_topic(["NBA finals 102-88 semifinal"], [])            # filtro disattivabile
    assert nllb_normalize("“Jacky’s family”") == "\"Jacky's family\""
    assert clean_unk(f"{UNK} Questo ha devastato la famiglia {UNK} , ha aggiunto {UNK} .") == \
        "Questo ha devastato la famiglia, ha aggiunto."


def test_international_stories_are_split_by_region():
    from newsfeed.digest import build_digest
    secs = [Section(r, r.title(), region=True) for r in ("italia", "europa", "usa", "russia", "cina",
                                                         "medio_oriente", "altri")]
    secs += [Section("geopolitica", "G", priority=1, hidden=True), Section("economia", "E", priority=2)]
    cfg = Config(settings=Settings(translate=False, regions_from="geopolitica"), sections=secs, sources=[],
                 root=Path("."))
    heads = {"medio_oriente": "Israel says it killed Hamas military chief in Gaza strike",
             "italia": "Meloni meets Trump at the White House on tariffs and Ukraine aid",
             "russia": "Ukrainian drones hit Russian fuel plant near Moscow overnight",
             "cina": "Xi Jinping hosts Kim Jong Un in Beijing for summit talks",
             "altri": "Baloch separatists kill eight hostages at Reko Diq mine site"}
    arts = []
    for k, (region, h) in enumerate(heads.items()):
        for j in range(3):
            arts.append(_a(f"https://o{j}.test/{k}", h, "geopolitica", source=f"O{j}", outlet=f"O{j}",
                           published=NOW - timedelta(hours=1 + j)))
    d = build_digest(cfg, arts, [], NOW, None)
    got = {sec["id"]: [st["headline"] for st in sec["stories"]] for sec in d["sections"]}
    assert "geopolitica" not in got                                     # sezione nascosta
    for region, h in heads.items():
        assert got[region] == [h], (region, got)


def test_subscriber_pages_promos_and_podcasts_are_dropped():
    from newsfeed.digest import _is_junk
    from newsfeed.fulltext import clean_blocks, subscriber_only

    post = [("p", "Da un post indignato su Facebook, due considerazioni sull’italiano neostandard."),
            ("h", "Abbonati al"),
            ("p", "Questa pagina fa parte dei contenuti visibili agli abbonati del Post. Se lo sei puoi accedere.")]
    assert subscriber_only(post)
    assert not subscriber_only([("p", "Il governo ha approvato la manovra, ha detto il ministro. " * 5)])
    promo = [("p", "A Natale, regala l’abbonamento al Post: un anno con tutti i podcast. Regala il Post"),
             ("p", "Il Consiglio dei ministri ha approvato il decreto sulle bollette, con 2,5 miliardi. " * 3)]
    assert [t for _, t in clean_blocks(promo, "Titolo")][0].startswith("Il Consiglio")
    assert _is_junk(_a("https://www.ilpost.it/episodes/x", "Ep. 179 – L’italiano neostandard", "economia",
                       lang="it"))
    assert _is_junk(_a("https://x.test/podcast/1", "Una puntata qualunque sul bilancio", "economia", lang="it"))
    assert not _is_junk(_a("https://x.test/a", "EU agrees 20th sanctions package against Russia", "geopolitica"))


def test_title_cleanup_wire_prefix_and_google_news_suffix():
    from newsfeed.fetch import tidy_title
    assert tidy_title(">>>ANSA/ Raid russo sull'albero di Natale", False)[0] == "Raid russo sull'albero di Natale"
    assert tidy_title("Cross-Border Banking: Where to Borrow - International Monetary Fund", True) == \
        ("Cross-Border Banking: Where to Borrow", "International Monetary Fund")
    assert tidy_title("Israele - Hamas, tregua a rischio", False)[0] == "Israele - Hamas, tregua a rischio"
