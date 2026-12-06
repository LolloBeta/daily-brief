"""Test end-to-end su feed sintetici (paesi e istituzioni inventati, nessuna notizia reale)."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

from newsfeed import fetch as fetch_mod
from newsfeed.__main__ import main
from newsfeed.cluster import build_stories, cluster, tokenize
from newsfeed.fetch import canonical_url, parse_feed
from newsfeed.models import Article, Section, Source, load_config
from newsfeed.store import Store
from newsfeed.digest import load_digests

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def rss(items: list[tuple]) -> bytes:
    """items: (title, link, summary, hours_ago | None)"""
    out = []
    for title, link, summary, h in items:
        date = f"<pubDate>{format_datetime(NOW - timedelta(hours=h))}</pubDate>" if h is not None else ""
        out.append(f"<item><title>{title}</title><link>{link}</link><description>{summary}</description>{date}</item>")
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>{"".join(out)}</channel></rss>'.encode()


FEEDS = {
    "https://a.test/world.xml": rss([
        ("Arvenia and Belmora agree to ceasefire talks in Valdora", "https://a.test/1?utm_source=rss",
         "Negotiators from Arvenia and Belmora will meet in Valdora next week, the first direct talks since the border war began.", 3),
        ("Arvenia and Belmora agree to ceasefire talks in Valdora", "https://a.test/1", "duplicate item", 3),
        ("Floods displace thousands in southern Kestria", "https://a.test/2",
         "Heavy monsoon rains have forced evacuations across three Kestrian provinces.", 5),
        ("Undated item about Quillon elections", "https://a.test/3", "Quillon votes on Sunday.", None),
    ]),
    "https://b.test/rss": rss([
        ("Valdora to host Arvenia-Belmora ceasefire negotiations", "https://b.test/x",
         "Arvenia and Belmora negotiators are expected in Valdora for ceasefire talks, officials said.", 2),
        ("Norland central bank raises interest rates to 4.5% as inflation persists", "https://b.test/y",
         "The Central Bank of Norland lifted its benchmark rate by a quarter point, citing sticky services inflation.", 6),
        ("Future-dated item on Zantor trade deficit", "https://b.test/z", "Zantor trade deficit widened.", -5),
    ]),
    "https://c.test/feed": rss([
        ("Ceasefire talks: Belmora and Arvenia to meet in Valdora", "https://c.test/p",
         "Diplomats confirmed Valdora will host talks between Arvenia and Belmora.", 1),
        ("Old story about Prandor mining strike", "https://c.test/old", "Strike in Prandor mines.", 80),
    ]),
    "https://c.test/business": rss([
        ("Norland lifts rates to 4.5%, inflation still sticky", "https://c.test/q",
         "Norland's central bank raised its benchmark interest rate to 4.5% on stubborn inflation.", 5),
    ]),
    "https://cb.test/press": rss([
        ("Monetary policy decision", "https://cb.test/pr1", "The Governing Board decided to raise the policy rate by 25 basis points.", 6.5),
    ]),
    "https://broken.test/rss": b"<html>not a feed</html>",
}

CONFIG = """
settings:
  site_title: "Test brief"
  window_hours: 30
  base_url: "https://example.test/news/"
sections:
  - {id: geopolitica, title: "Politica internazionale"}
  - {id: economia, title: "Economia e mercati", priority: 2}
  - {id: istituzioni, title: "Banche centrali", rank: recency}
sources:
  - {name: "Alpha World", outlet: "Alpha", section: geopolitica, url: "https://a.test/world.xml"}
  - {name: "Beta",        section: geopolitica, url: "https://b.test/rss", paywall: true}
  - {name: "Gamma World", outlet: "Gamma", section: geopolitica, url: "https://c.test/feed"}
  - {name: "Gamma Biz",   outlet: "Gamma", section: economia,    url: "https://c.test/business"}
  - {name: "CB Norland",  section: istituzioni, url: "https://cb.test/press"}
  - {name: "Broken",      section: economia, url: "https://broken.test/rss"}
"""


class FakeResponse:
    def __init__(self, url):
        self.content = FEEDS.get(url, b"")
        self.status_code = 200 if url in FEEDS else 404


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    (tmp_path / "config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(fetch_mod.requests.Session, "get", lambda self, url, **kw: FakeResponse(url))
    return tmp_path


def src(name="S", section="geopolitica", outlet=None):
    return Source(name=name, section=section, url="https://x.test", outlet=outlet or name)


# --- unità ---------------------------------------------------------------------------------

def test_canonical_url_strips_tracking():
    assert canonical_url("http://Site.test/a/?utm_source=x&id=3#frag") == "https://site.test/a?id=3"


def test_parse_feed_dedup_dates_and_clamp():
    arts, err = parse_feed(FEEDS["https://a.test/world.xml"], src(), now=NOW)
    assert err is None
    assert len(arts) == 3  # il duplicato (stesso URL canonico) è scartato
    assert arts[2].published is None
    future, _ = parse_feed(FEEDS["https://b.test/rss"], src(), now=NOW)
    assert all(a.published <= NOW for a in future)


def test_parse_feed_invalid():
    arts, err = parse_feed(FEEDS["https://broken.test/rss"], src())
    assert arts == [] and err


def test_tokenize():
    toks = tokenize("The G7 says rates rise in 2026, as Norland's banks react 45")
    assert "g7" in toks and "2026" in toks and "rate" in toks and "bank" in toks
    assert "the" not in toks and "says" not in toks and "45" not in toks


def test_store_keeps_first_seen_and_window():
    with Store(":memory:") as st:
        a = Article("S", "S", "geopolitica", "t", "https://x.test/1", "", None)
        st.upsert([a], now=NOW - timedelta(hours=50))
        st.upsert([a], now=NOW)  # rivisto oggi: first_seen non deve cambiare
        assert st.window(NOW - timedelta(hours=30)) == []
        assert len(st.window(NOW - timedelta(hours=60))) == 1
        assert st.prune(1, now=NOW) == 1


def test_clustering_groups_same_story_only():
    arts = []
    for url, feed in FEEDS.items():
        if "broken" in url:
            continue
        a, _ = parse_feed(feed, src(url), now=NOW)
        arts += [x for x in a if x.published]
    groups = cluster(arts, threshold=0.30)
    sizes = sorted((len(g) for g in groups), reverse=True)
    ceasefire = next(g for g in groups if any("ceasefire" in a.title.lower() for a in g))
    rates = next(g for g in groups if any("4.5%" in a.title for a in g))
    assert len(ceasefire) == 3, [a.title for a in ceasefire]
    assert len(rates) == 2, [a.title for a in rates]
    assert sizes.count(1) == len(groups) - 2  # tutto il resto resta separato


def test_outlet_counted_once_and_ranking():
    t = NOW - timedelta(hours=1)
    arts = [
        Article("A1", "A", "geopolitica", "Arvenia Belmora ceasefire talks Valdora", "https://1", "", t),
        Article("A2", "A", "geopolitica", "Arvenia Belmora ceasefire talks Valdora", "https://2", "", t),
        Article("B", "B", "geopolitica", "Kestria floods displace thousands", "https://3", "", t),
        Article("C", "C", "geopolitica", "Kestria floods: thousands displaced", "https://4", "", t),
    ]
    secs = [Section("geopolitica", "G")]
    out = build_stories(arts, secs, NOW, threshold=0.3, half_life_hours=12, max_per_section=10)["geopolitica"]
    assert [len(s.outlets) for s in out] == [2, 1]  # due feed della stessa testata contano come una
    assert "Kestria" in out[0].lead.title


# --- end-to-end ----------------------------------------------------------------------------

def test_run_end_to_end(project):
    assert main(["run", "-c", str(project / "config.yaml")]) == 0
    site = project / "site"
    html = (site / "index.html").read_text(encoding="utf-8")
    assert "Arvenia" in html and "3 testate" in html
    assert "Broken" in html  # elencata tra le fonti non raggiunte
    assert "Prandor" not in html  # fuori finestra (80 h)
    assert "Quillon" in html  # senza data → datata con first_seen

    import json
    d = load_digests(project / "archive")[0]
    geo = {s["id"]: s for s in d["sections"]}["geopolitica"]["stories"]
    assert geo[0]["n_outlets"] == 3
    econ = {s["id"]: s for s in d["sections"]}["economia"]["stories"]
    assert econ[0]["n_outlets"] == 2 and "Norland" in econ[0]["headline"]

    root = ET.parse(site / "feed.xml").getroot()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = root.findall("a:entry", ns)
    assert len(entries) == 1
    assert entries[0].find("a:link", ns).get("href").startswith("https://example.test/news/archive/")
    assert (site / "archive" / "index.html").exists()

    # una seconda esecuzione non duplica articoli e sovrascrive il digest del giorno
    assert main(["run", "-c", str(project / "config.yaml")]) == 0
    assert len(list((project / "archive").glob("*.json*"))) == 1


def test_check_reports_broken(project, capsys):
    assert main(["check", "-c", str(project / "config.yaml")]) == 1
    out = capsys.readouterr().out
    assert "5/6 feed funzionanti" in out


def test_shipped_config_is_valid():
    cfg = load_config(Path(__file__).parents[1] / "config.yaml")
    assert len(cfg.sources) >= 20
    # le fonti puntano alle sezioni d'origine; le aree geografiche ricevono le storie dal classificatore
    assert {s.section for s in cfg.sources} == {x.id for x in cfg.sections if not x.region}
    assert {x.id for x in cfg.sections if x.region} >= {"italia", "europa", "usa", "russia", "cina", "medio_oriente"}


# --- qualità del clustering ----------------------------------------------------------------
# Titoli generici (senza sommario: caso più difficile) etichettati a mano; 0 = storia isolata.
H = [
 ("A","Fed holds interest rates steady, signals two cuts later this year",1),
 ("B","Federal Reserve keeps rates unchanged as inflation cools",1),
 ("C","Fed leaves benchmark rate on hold, Powell says cuts still possible",1),
 ("D","Fed's Waller says labour market is softening",0),
 ("A","China tightens export controls on rare earths",2),
 ("E","Beijing expands rare earth export restrictions in blow to chipmakers",2),
 ("B","China's GDP growth slows to 4.6% in third quarter",0),
 ("C","China retail sales beat expectations",0),
 ("D","EU agrees new sanctions package against Russia",3),
 ("E","European Union adopts 20th sanctions package on Russia over Ukraine war",3),
 ("A","Russia launches massive drone strike on Kyiv",4),
 ("B","Ukraine says Russian drones hit Kyiv energy infrastructure overnight",4),
 ("C","EU leaders clash over migration at Brussels summit",0),
 ("D","Oil prices jump as Middle East tensions rise",5),
 ("E","Brent crude climbs above $80 on supply fears",5),
 ("A","ECB keeps rates on hold, Lagarde says inflation near target",6),
 ("B","European Central Bank holds rates steady for third meeting",6),
 ("C","Trump threatens new tariffs on European cars",0),
 ("D","Trump says tariffs on China will stay",0),
 ("E","Japan's Nikkei hits record high",0),
 ("A","Bank of Japan raises rates to highest level in 30 years",0),
 ("B","UK inflation falls to 2.8% in October",0),
 ("C","Israel and Hamas resume ceasefire negotiations in Cairo",7),
 ("D","Ceasefire talks between Israel and Hamas restart in Egypt",7),
 ("E","German economy contracts again as industry struggles",8),
 ("A","Germany's economy shrinks for second quarter in a row",8),
]


def test_clustering_quality_on_labelled_headlines():
    import itertools
    t = NOW
    arts = [Article(o, o, "x", h, f"https://{i}", "", t) for i, (o, h, _) in enumerate(H)]
    label = {f"https://{i}": g for i, (_, _, g) in enumerate(H)}
    pred = {a.link: k for k, grp in enumerate(cluster(arts, 0.30)) for a in grp}
    tp = fp = fn = 0
    for x, y in itertools.combinations(label, 2):
        same, together = label[x] == label[y] != 0, pred[x] == pred[y]
        tp += same and together
        fp += together and not same
        fn += same and not together
    precision, recall = tp / (tp + fp), tp / (tp + fn)
    assert precision >= 0.85 and recall >= 0.75, (precision, recall)
    # il veto sulle banche centrali impedisce di unire decisioni di Fed e BCE
    fed = next(g for g in cluster(arts, 0.30) if any(a.title.startswith("Fed holds") for a in g))
    assert not any("ECB" in a.title or "European Central" in a.title for a in fed)


# --- immagini e layout ---------------------------------------------------------------------

def test_entry_image_extraction():
    feed = b"""<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel><title>t</title>
    <item><title>One</title><link>https://x.test/1</link>
      <media:content url="https://img.test/small.jpg" width="140" medium="image"/>
      <media:content url="https://img.test/big.jpg" width="460" medium="image"/></item>
    <item><title>Two</title><link>https://x.test/2</link>
      <media:thumbnail url="https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg" width="240"/></item>
    <item><title>Three</title><link>https://x.test/3</link>
      <description>&lt;p&gt;&lt;img src="https://img.test/inline.png"&gt; text&lt;/p&gt;</description></item>
    <item><title>Four</title><link>https://x.test/4</link><description>no image</description></item>
    </channel></rss>"""
    arts, _ = parse_feed(feed, src(), now=NOW)
    assert [a.image for a in arts] == [
        "https://img.test/big.jpg",
        "https://ichef.bbci.co.uk/ace/standard/800/cpsprodpb/abc.jpg",
        "https://img.test/inline.png",
        None,
    ]


def test_each_story_appears_once_on_page(project):
    import json
    from newsfeed.render import layout
    main(["run", "-c", str(project / "config.yaml")])
    d = load_digests(project / "archive")[0]
    total = sum(len(s["stories"]) for s in d["sections"])
    lay = layout(d)
    placed = lay["front"] + lay["brief"] + lay["latest"] + lay["inst_top"] + [s for _, ss in lay["sections"] for s in ss]
    assert len(placed) == total and len({id(s) for s in placed}) == total


# --- fonti dal foglio Excel, Google News, ruoli --------------------------------------------

ROOT = Path(__file__).parents[1]


def test_import_sources_from_spreadsheet(tmp_path):
    from newsfeed.importer import import_sources
    sources, skipped = import_sources(ROOT / "fonti.xlsx", tmp_path / "s.yaml")
    assert len(sources) == 212 and len(skipped) == 1 and "modello" in skipped[0]
    by = {s["name"]: s for s in sources}
    assert by["ANSA — Mondo"]["section"] == "geopolitica" and by["ANSA — Mondo"]["outlet"] == "ANSA"
    assert by["La Stampa"]["role"] == "support"
    assert by["BCE — Press, discorsi, blog"]["section"] == "istituzioni"
    assert by["BLS — CPI latest"]["section"] == "dati"
    assert by["Limes"]["section"] == "analisi"
    assert by["Reuters (via Google News) — World"]["outlet"] == "Reuters"
    assert by["Google News — Mondo (edizione IT)"]["role"] == "aggregator"
    assert by["Financial Times — Markets"]["access"] == "paywall"
    assert by["la Repubblica — Esteri"]["access"] == "partial"
    assert by["Tagesschau (ARD) — Ausland"]["access"] == "free" and by["Tagesschau (ARD) — Ausland"]["lang"] == "de"
    assert by["Kommersant (Коммерсантъ) — Notizie"]["role"] == "support"
    # il file generato è caricabile dalla configurazione
    (tmp_path / "config.yaml").write_text((ROOT / "config.yaml").read_text().replace("sources.yaml", "s.yaml"))
    import yaml
    extra = len(yaml.safe_load((ROOT / "config.yaml").read_text()).get("sources") or [])  # fonti aggiunte a mano
    assert len(load_config(tmp_path / "config.yaml").sources) == 212 + extra


def test_google_news_title_suffix_and_aggregator_outlet():
    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>
    <item><title>Fed cuts rates by a quarter point - Reuters</title><link>https://news.google.com/rss/articles/abc?oc=5</link>
      <source url="https://www.reuters.com">Reuters</source><pubDate>Sun, 06 Dec 2026 08:00:00 GMT</pubDate></item>
    <item><title>Tassi, la Fed taglia di un quarto di punto - Il Sole 24 ORE</title><link>https://news.google.com/rss/articles/def</link>
      <source url="https://www.ilsole24ore.com">Il Sole 24 ORE</source></item>
    </channel></rss>"""
    wire = Source(name="Reuters (via Google News)", section="economia", url="https://news.google.com/rss/search?q=x", outlet="Reuters")
    arts, _ = parse_feed(feed, wire, now=NOW)
    assert arts[0].title == "Fed cuts rates by a quarter point" and arts[0].outlet == "Reuters"
    agg = Source(name="Google News IT", section="economia", url="https://news.google.com/rss/headlines/x",
                 outlet="Google News", role="aggregator")
    arts, _ = parse_feed(feed, agg, now=NOW)
    assert [a.outlet for a in arts] == ["Reuters", "Il Sole 24 ORE"]
    assert arts[1].title == "Tassi, la Fed taglia di un quarto di punto"


def test_support_feeds_confirm_but_do_not_create_stories():
    t = NOW - timedelta(hours=1)
    mk = lambda src, title, role="news", sec="geopolitica": Article(src, src, sec, title, f"https://{src}/{title[:9]}", "", t, role=role)
    arts = [
        mk("A", "Arvenia Belmora ceasefire talks open in Valdora"),
        mk("Gen", "Arvenia Belmora ceasefire talks in Valdora", role="support"),
        mk("Gen", "Local football derby ends in draw", role="support"),
        mk("Gen2", "Local football derby: draw in the city", role="support"),
    ]
    secs = [Section("geopolitica", "G")]
    out = build_stories(arts, secs, NOW, threshold=0.3, half_life_hours=12, max_per_section=10)["geopolitica"]
    assert len(out) == 1 and len(out[0].outlets) == 2  # la storia "support-only" (calcio) è scartata
    assert out[0].lead.source == "A"


def test_recency_sections_are_clustered_separately():
    t = NOW - timedelta(hours=1)
    arts = [
        Article("News", "News", "economia", "Fed cuts interest rates by a quarter point", "https://n/1", "", t),
        Article("Fed", "Fed", "istituzioni", "Fed cuts interest rates by a quarter point", "https://f/1", "", t),
    ]
    secs = [Section("economia", "E"), Section("istituzioni", "I", rank="recency")]
    out = build_stories(arts, secs, NOW, threshold=0.3, half_life_hours=12, max_per_section=10)
    assert len(out["economia"]) == 1 and len(out["istituzioni"]) == 1


def test_no_chaining_on_large_random_corpus():
    import random
    rnd = random.Random(1)
    vocab = [f"w{i}" for i in range(20000)]
    weights = [1 / (i + 1) ** 1.05 for i in range(20000)]
    arts = [Article("s", "s", "x", " ".join(rnd.choices(vocab, weights, k=9)), f"https://r{i}",
                    " ".join(rnd.choices(vocab, weights, k=30)), NOW) for i in range(3000)]
    assert max(len(g) for g in cluster(arts, 0.30)) <= 5


def test_big_story_still_merges():
    V = ["Fed cuts interest rates by quarter point, first cut this year",
         "Federal Reserve lowers rates for the first time in 2026",
         "Fed delivers first rate cut of the year as job market cools",
         "Powell: Fed cuts rates by 25 basis points, signals more to come",
         "US central bank cuts benchmark rate to 3.75%",
         "Fed lowers borrowing costs as inflation eases",
         "Federal Reserve cuts rates, Powell says further easing possible",
         "Fed trims rates by a quarter point in split decision",
         "Fed cuts rates; two officials dissent"]
    S = "The Federal Reserve cut its benchmark interest rate by a quarter percentage point, citing a cooling labour market."
    arts = [Article(f"o{i}", f"o{i}", "x", h, f"https://v{i}", S if i % 2 == 0 else "", NOW) for i, h in enumerate(V)]
    arts += [Article(f"n{i}", f"n{i}", "x", h, f"https://n{i}", "", NOW) for i, h in enumerate(
        ["China exports rebound in November", "Oil falls as OPEC weighs output", "UK inflation falls to 2.8%"])]
    biggest = max(cluster(arts, 0.30), key=len)
    assert len(biggest) >= 6 and all(a.link.startswith("https://v") for a in biggest)


def test_country_and_acronym_handling():
    assert tokenize("US inflation falls")[0] == "usa" and "us" not in tokenize("Tell us more")
    arts = [Article("A", "A", "x", "UK inflation falls to 2.8% in October", "https://1", "", NOW),
            Article("B", "B", "x", "US inflation falls to 2.8% in October", "https://2", "", NOW),
            Article("C", "C", "x", "Inflation in the UK falls to 2.8%", "https://3", "", NOW)]
    groups = sorted((sorted(a.source for a in g) for g in cluster(arts, 0.30)), key=len)
    assert groups == [["B"], ["A", "C"]]


# --- traduzione, leggibilità, link tradotti ------------------------------------------------

from newsfeed.digest import build_digest, is_informative
from newsfeed.translate import Translator, TranslationUnavailable, translated_link
from newsfeed.models import Config, Settings


class FakeEngine:
    """Motore finto: dizionario fisso, conta le chiamate."""
    name = "argos"
    DICT = {
        ("de", "en"): {"Waffenruhe-Gespräche zwischen Arvenia und Belmora in Valdora": "Ceasefire talks between Arvenia and Belmora in Valdora"},
        ("en", "it"): {"Arvenia and Belmora agree to ceasefire talks in Valdora": "Arvenia e Belmora concordano colloqui di cessate il fuoco a Valdora",
                       "Ceasefire talks between Arvenia and Belmora in Valdora": "Colloqui di cessate il fuoco tra Arvenia e Belmora a Valdora",
                       "Norland raises interest rates to 4.5% as inflation persists": "Il Norland alza i tassi al 4,5% per l'inflazione persistente",
                       "Why Norland's rate decision matters": "Perché conta la decisione del Norland"},
    }

    def __init__(self):
        self.calls = 0

    def translate(self, texts, src, tgt):
        self.calls += 1
        d = self.DICT.get((src, tgt))
        if d is None:
            if src != "en" and tgt != "en":
                return self.translate(self.translate(texts, src, "en"), "en", tgt)
            raise TranslationUnavailable(f"{src}->{tgt}")
        return [d.get(t, f"[{tgt}] {t}") for t in texts]


def _cfg(**settings) -> Config:
    return Config(settings=Settings(**settings), sections=[Section("geopolitica", "G"), Section("economia", "E", priority=2)],
                  sources=[], root=Path("."))


def test_is_informative():
    assert is_informative("Arvenia and Belmora agree to ceasefire talks in Valdora")
    assert not is_informative("Why Norland's rate decision matters")
    assert not is_informative("Will the ceasefire hold in Valdora?")
    assert not is_informative("Opinion: the case for patience")
    assert not is_informative("Ceasefire talks")


def test_translated_link():
    url = translated_link("https://www.spiegel.de/ausland/a-1.html?x=1", "de", "it")
    assert url.startswith("https://translate.google.com/translate?sl=de&tl=it&hl=it&u=")
    assert "https%3A%2F%2Fwww.spiegel.de%2Fausland%2Fa-1.html%3Fx%3D1" in url


def test_translator_cache_and_failure():
    eng = FakeEngine()
    with Store(":memory:") as st:
        tr = Translator(st.conn, Path("/nonexistent"), argos=eng, deepl_key="", engine="argos")
        a = tr.translate(["Arvenia and Belmora agree to ceasefire talks in Valdora"], "en", "it")
        b = tr.translate(["Arvenia and Belmora agree to ceasefire talks in Valdora"], "en", "it")
        assert a == b and a[0].startswith("Arvenia e Belmora") and eng.calls == 1  # seconda volta dalla cache
        assert tr.translate(["Привет"], "ru", "en") == [None] and "ru→en" in tr.unavailable  # nessun crash


def test_deepl_used_for_display_within_budget():
    class FakeDeepL:
        name = "deepl"
        def __init__(self): self.chars = 0
        def translate(self, texts, src, tgt):
            self.chars += sum(map(len, texts)); return [f"<deepl> {t}" for t in texts]
    dl = FakeDeepL()
    with Store(":memory:") as st:
        tr = Translator(st.conn, Path("/x"), argos=FakeEngine(), deepl=dl, deepl_budget=60, engine="argos")
        assert tr.translate(["A short title"], "en", "it", prefer_quality=True)[0].startswith("<deepl>")
        out = tr.translate(["A much longer title that would exceed the remaining monthly budget"], "en", "it",
                           prefer_quality=True)[0]
        assert out.startswith("[it]")  # budget esaurito → motore locale


def test_multilingual_clustering_readability_and_links():
    t = NOW - timedelta(hours=1)
    arts = [
        Article("FT", "FT", "geopolitica", "Arvenia and Belmora agree to ceasefire talks in Valdora", "https://ft/1", "", t,
                lang="en", access="paywall"),
        Article("Tagesschau", "Tagesschau", "geopolitica", "Waffenruhe-Gespräche zwischen Arvenia und Belmora in Valdora",
                "https://www.tagesschau.de/a", "Kurzer Text.", t, lang="de", access="free"),
        Article("Les Echos", "Les Echos", "economia", "Norland raises interest rates to 4.5% as inflation persists",
                "https://lesechos/1", "", t, lang="en", access="paywall"),
        Article("Paywalled", "Paywalled", "economia", "Why Norland's rate decision matters", "https://pw/1", "", t,
                lang="en", access="paywall"),
    ]
    with Store(":memory:") as st:
        tr = Translator(st.conn, Path("/x"), argos=FakeEngine(), deepl_key="", engine="argos")
        d = build_digest(_cfg(), arts, [], NOW, tr)
    geo = {s["id"]: s for s in d["sections"]}["geopolitica"]["stories"]
    eco = {s["id"]: s for s in d["sections"]}["economia"]["stories"]
    # tedesco + inglese uniti grazie al titolo tradotto
    assert len(geo) == 1 and geo[0]["n_outlets"] == 2
    # leggibile grazie a Tagesschau (gratis): link alla traduzione italiana, con lingua citata
    assert geo[0]["readable"] and geo[0]["outlet"] == "Tagesschau" and geo[0]["lang_name"] == "tedesco"
    assert geo[0]["link_tr"].startswith("https://translate.google.com/translate?sl=de&tl=it")
    assert geo[0]["headline"].startswith("Colloqui di cessate il fuoco")
    assert geo[0]["headline_orig"].startswith("Waffenruhe")
    # a pagamento: resta solo il titolo informativo, il teaser "Why…" sparisce
    assert [s["headline"] for s in eco] == ["Il Norland alza i tassi al 4,5% per l'inflazione persistente"]
    assert eco[0]["readable"] is False and eco[0]["link_tr"] is None


def test_render_shows_readable_and_title_only(project):
    import json
    from newsfeed.render import render_digest_page
    cfg = load_config(project / "config.yaml")
    d = {"date": NOW.date().isoformat(), "generated_at": NOW.isoformat(), "timezone": "Europe/Rome", "window_hours": 30,
         "stats": {"articles": 2, "outlets": 2, "stories_shown": 2, "failed_sources": []}, "sidebar_section": "",
         "sections": [{"id": "geopolitica", "title": "G", "rank": "coverage", "stories": []},
                      {"id": "economia", "title": "E", "rank": "coverage", "stories": []},
                      {"id": "istituzioni", "title": "I", "rank": "recency", "stories": []}]}
    base = {"summary": "", "score": 1, "n_outlets": 1, "first_published": NOW.isoformat(), "last_published": NOW.isoformat(),
            "image": None, "translated": True}
    free = dict(base, headline="Colloqui a Valdora", headline_orig="Gespräche in Valdora", lang="de", lang_name="tedesco",
                outlet="Tagesschau", link="https://t/1", link_tr="https://translate.google.com/translate?u=x", readable=True,
                access="free", articles=[{"source": "T", "outlet": "Tagesschau", "title": "Colloqui a Valdora",
                "title_orig": "Gespräche in Valdora", "lang": "de", "lang_name": "tedesco", "paywall": False,
                "link": "https://t/1", "link_tr": "https://translate.google.com/translate?u=x"}])
    pay = dict(base, headline="Il Norland alza i tassi", headline_orig="Norland raises rates", lang="en",
               lang_name="inglese", outlet="FT", link="https://ft/1", link_tr=None, readable=False, access="paywall",
               score=0.5, articles=[{"source": "FT", "outlet": "FT", "title": "Il Norland alza i tassi",
               "title_orig": "Norland raises rates", "lang": "en", "lang_name": "inglese", "paywall": True,
               "link": "https://ft/1", "link_tr": None}])
    d["sections"][0]["stories"] = [free]
    d["sections"][1]["stories"] = [pay] + [dict(pay, headline=f"Altro {i}", score=0.1) for i in range(7)]
    html = render_digest_page(json.loads(json.dumps(d)), cfg)
    assert "Leggi in italiano" in html and "tradotto dal tedesco" in html and "originale" in html
    from newsfeed.translate import from_lang
    assert from_lang("en") == "dall'inglese" and from_lang("ar") == "dall'arabo" and from_lang("ru") == "dal russo"
    assert "Solo titolo" in html and "Originale in inglese: Norland raises rates" in html


def test_junk_titles_and_per_outlet_cap():
    t = NOW - timedelta(hours=1)
    arts = [Article("AP", "AP", "geopolitica", "AP News Search", "https://ap/1", "", t, lang="en")]
    topics = ["Mortgage risk and borrower leverage", "Tariff pass-through to consumer prices",
              "Labour supply of older workers", "Mobile money taxation in Tanzania", "Food systems and nitrogen history",
              "Drug use and administrative burden", "Venture capital and green innovation", "Housing supply elasticities"]
    arts += [Article("NBER", "NBER", "analisi", topic, f"https://nber/{i}", "", t - timedelta(minutes=i), lang="en")
             for i, topic in enumerate(topics)]
    arts += [Article("ICG", "ICG", "analisi", "Avoiding Colombia's escalation trap in the north", "https://icg/1", "", t,
                     lang="en")]
    cfg = Config(settings=Settings(), sections=[Section("geopolitica", "G"),
                 Section("analisi", "A", rank="recency")], sources=[], root=Path("."))
    d = build_digest(cfg, arts, [], NOW, None)
    sec = {s["id"]: s for s in d["sections"]}
    assert sec["geopolitica"]["stories"] == []  # "AP News Search" scartato
    outlets = [st["outlet"] for st in sec["analisi"]["stories"]]
    assert outlets.count("NBER") == 3 and "ICG" in outlets


def test_archive_is_compressed_and_backward_compatible(tmp_path):
    from newsfeed.digest import save_digest
    (tmp_path / "2026-12-05.json").write_text('{"date": "2026-12-05"}')
    save_digest({"date": "2026-12-06", "x": 1}, tmp_path)
    assert [d["date"] for d in load_digests(tmp_path)] == ["2026-12-06", "2026-12-05"]
    assert (tmp_path / "2026-12-06.json.gz").exists()


# --- lettura nel sito: testo completo, robots.txt, cifratura -------------------------------

ARTICLE_HTML = """<html><head><meta property="og:image" content="https://img.test/a.jpg"></head><body>
<nav>Home Sport Meteo</nav><article><h1>Gespräche in Valdora</h1>
<p>Die Regierung von Arvenia hat am Sonntag erklärt, dass sie zu direkten Gesprächen mit Belmora bereit sei. Das Treffen
soll in der kommenden Woche in Valdora stattfinden, wie ein Sprecher des Außenministeriums mitteilte.</p>
<h2>Erste Schritte</h2>
<p>Beobachter sehen darin einen ersten Schritt zur Deeskalation. Seit Beginn des Grenzkriegs sind nach Angaben der
Vereinten Nationen tausende Menschen aus der Region geflohen, viele davon in die Nachbarländer.</p>
<p>Ein Sprecher sagte, man wolle Frieden. Weitere Einzelheiten über den Ablauf der Gespräche wurden zunächst nicht
genannt; die Delegationen sollen am Montag eintreffen und zunächst getrennt beraten.</p></article>
<footer>Impressum Datenschutz</footer></body></html>"""


class _Resp:
    def __init__(self, status, text="", url="", ctype="text/html; charset=utf-8"):
        self.status_code, self.text, self.url = status, text, url
        self.headers = {"Content-Type": ctype}


def test_fulltext_respects_robots_and_extracts(monkeypatch):
    pytest.importorskip("trafilatura")
    from newsfeed.fulltext import FullTextFetcher

    def fake_get(self, url, **kw):
        if url == "https://ok.test/robots.txt":
            return _Resp(404)
        if url == "https://no.test/robots.txt":
            return _Resp(200, "User-agent: *\nDisallow: /")
        if url.startswith("https://ok.test/doc"):
            return _Resp(200, "%PDF-1.7", url, "application/pdf")
        if url.startswith("https://ok.test/short"):
            return _Resp(200, "<html><body><p>Abbonati per leggere.</p></body></html>", url)
        return _Resp(200, ARTICLE_HTML, url)

    monkeypatch.setattr(fetch_mod.requests.Session, "get", fake_get)
    with Store(":memory:") as st:
        f = FullTextFetcher(st.conn, min_chars=300)
        res = f.fetch(["https://ok.test/a", "https://no.test/b", "https://ok.test/short", "https://ok.test/doc",
                       "https://ok.test/paper.pdf"])
        assert res["https://ok.test/doc"].status == "not_html" and res["https://ok.test/paper.pdf"].status == "not_html"
        assert res["https://ok.test/a"].ok and res["https://ok.test/a"].blocks[1] == ("h", "Erste Schritte")
        assert res["https://ok.test/a"].image == "https://img.test/a.jpg"
        assert res["https://no.test/b"].status == "robots"
        assert res["https://ok.test/short"].status == "short"
        # seconda volta: dalla cache, nessuna richiesta
        monkeypatch.setattr(fetch_mod.requests.Session, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
        assert f.fetch(["https://ok.test/a"])["https://ok.test/a"].ok


def test_page_locker_roundtrip():
    pytest.importorskip("cryptography")
    import base64, gzip, re
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from newsfeed.crypto import PageLocker, derive_key
    salt = b"0123456789abcdef"
    page = PageLocker("segreta", salt, "Daily Brief").lock("<p>testo privato</p>")
    assert "testo privato" not in page and "Daily Brief" in page
    get = lambda k: re.search(k + r':"([^"]*)"', page).group(1)
    plain = AESGCM(derive_key("segreta", salt)).decrypt(base64.b64decode(get("iv")), base64.b64decode(get("data")), None)
    assert gzip.decompress(plain) == b"<p>testo privato</p>"


def _locked_site(tmp_path):
    from newsfeed.crypto import PageLocker
    from newsfeed.fulltext import page_id
    from newsfeed.render import render_site
    cfg = load_config(ROOT / "config.yaml")
    cfg.root = tmp_path
    st = {"headline": "Colloqui a Valdora", "headline_orig": "Gespräche in Valdora", "lang": "de", "lang_name": "tedesco",
          "outlet": "Tagesschau", "link": "https://t.test/1", "link_tr": None, "readable": True, "access": "free",
          "image": None, "summary": "Arvenia pronta a trattare.", "score": 2, "n_outlets": 1,
          "first_published": NOW.isoformat(), "last_published": NOW.isoformat(), "translated": True,
          "articles": [{"source": "T", "outlet": "Tagesschau", "title": "Colloqui a Valdora", "title_orig": "Gespräche",
                        "lang": "de", "lang_name": "tedesco", "paywall": False, "link": "https://t.test/1", "link_tr": None}]}
    d = {"date": NOW.date().isoformat(), "generated_at": NOW.isoformat(), "timezone": "Europe/Rome", "window_hours": 30,
         "stats": {"articles": 1, "outlets": 1, "stories_shown": 1, "failed_sources": []}, "sidebar_section": "",
         "sections": [{"id": "geopolitica", "title": "Politica internazionale", "rank": "coverage", "stories": [st]}]}
    pages = {page_id("https://t.test/1"): {"blocks": [("p", "Die Regierung ist bereit."), ("h", "Schritte"),
                                                      ("p", "Beobachter sehen Deeskalation.")],
                                           "blocks_tr": ["Il governo è pronto.", "Passi", "Gli osservatori vedono distensione."],
                                           "image": None}}
    return cfg, d, pages, page_id("https://t.test/1"), PageLocker, render_site


def test_article_pages_only_when_locked(tmp_path):
    pytest.importorskip("cryptography")
    cfg, d, pages, pid, PageLocker, render_site = _locked_site(tmp_path)
    import copy
    out = render_site([copy.deepcopy(d)], cfg, pages, locker=None)  # niente password → niente testo pubblicato
    assert not (out / "a").exists() and "Die Regierung" not in (out / "index.html").read_text()
    out = render_site([copy.deepcopy(d)], cfg, pages, locker=PageLocker("pw", b"s" * 16, "Daily Brief"))
    page = (out / "a" / f"{pid}.html").read_text()
    assert "Il governo è pronto" not in page and "Sito privato" in page  # tutto cifrato
    assert (out / "robots.txt").read_text().startswith("User-agent: *")


def test_locked_site_opens_in_browser_with_password(tmp_path):
    pytest.importorskip("cryptography")
    sync_api = pytest.importorskip("playwright.sync_api")
    cfg, d, pages, pid, PageLocker, render_site = _locked_site(tmp_path)
    out = render_site([d], cfg, pages, locker=PageLocker("pw-giusta", b"s" * 16, "Daily Brief"))
    try:
        with sync_api.sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            pg.goto((out / "index.html").as_uri())
            pg.fill("#pw", "sbagliata"); pg.click("button")
            pg.wait_for_function("document.getElementById('err').textContent.includes('errata')", timeout=20000)
            pg.fill("#pw", "pw-giusta"); pg.click("button")
            pg.wait_for_selector("text=Leggi nel sito", timeout=20000)
            pg.click("text=Leggi nel sito")  # la chiave ricordata apre anche la pagina articolo
            pg.wait_for_selector("text=Il governo è pronto.", timeout=20000)
            assert pg.is_hidden("text=Die Regierung ist bereit.")
            assert pg.locator("button.ot").count() == 2  # uno per paragrafo tradotto, nascosto finché non serve
            pg.click("#allorig")
            assert pg.is_visible("text=Die Regierung ist bereit.") and pg.is_visible("text=Beobachter sehen Deeskalation.")
            pg.click("#allorig")
            assert pg.is_hidden("text=Die Regierung ist bereit.")
            assert pg.is_visible("text=Tradotto automaticamente dal tedesco")
            b.close()
    except Exception as exc:
        if "Executable doesn't exist" in str(exc):
            pytest.skip("browser di playwright non installato")
        raise


def test_clean_blocks_removes_title_dates_and_email_mask():
    from newsfeed.fulltext import clean_blocks
    title = "Federal Reserve Board announces approval of application by First Bancorp"
    blocks = [("p", "December 04, 2026"), ("h", title), ("p", "For release at 4:30 p.m. EST"),
              ("p", "The Federal Reserve Board on Friday announced its approval of the application by First Bancorp, "
                    "of Southern Pines, North Carolina, to merge with First Carolina Bancshares Corporation."),
              ("h", "Background"), ("p", "For media inquiries, please email [email protected] or call (202) 452-2955.")]
    out = clean_blocks(blocks, title)
    assert out[0][1].startswith("The Federal Reserve Board on Friday")
    assert ("h", "Background") in out
    assert out[-1][1] == "For media inquiries, please email or call (202) 452-2955."


def test_clean_blocks_drops_trailing_calls_to_action():
    from newsfeed.fulltext import clean_blocks
    body = ("Fa discutere il contenuto della trascrizione di una conversazione tra il presidente francese e il primo "
            "ministro britannico, durante la quale avrebbero discusso del conflitto.")
    blocks = [("p", body), ("p", "Guarda il video qui sotto o sul canale YouTube “La Penna nel Fianco”"),
              ("p", "Iscriviti alla nostra newsletter")]
    assert clean_blocks(blocks, "Titolo") == [("p", body)]
    # un paragrafo vero che cita YouTube ma è lungo resta
    long_p = ("YouTube " + "testo " * 60).strip()
    assert clean_blocks([("p", body), ("p", long_p)], "T")[-1][1] == long_p


def test_nllb_preferred_and_argos_cache_reused_when_nllb_fails():
    class FakeNLLB:
        name = "nllb"
        def __init__(self, fail=False): self._failed, self.fail, self.calls = None, fail, 0
        def supports(self, s, t): return True
        def translate(self, texts, src, tgt):
            self.calls += 1
            if self.fail:
                self._failed = "giù"; raise TranslationUnavailable("giù")
            return [f"<nllb> {t}" for t in texts]
    argos = FakeEngine()
    with Store(":memory:") as st:
        # 1) con NLLB funzionante: usa NLLB e ignora le vecchie traduzioni Argos in cache
        Translator(st.conn, Path("/x"), argos=argos, deepl_key="", engine="argos").translate(["Hello world"], "en", "it")
        tr = Translator(st.conn, Path("/x"), argos=argos, deepl_key="", nllb=FakeNLLB())
        assert tr.translate(["Hello world"], "en", "it") == ["<nllb> Hello world"]
        # 2) NLLB giù: si riusa la cache Argos senza ritradurre
        calls = argos.calls
        tr2 = Translator(st.conn, Path("/x"), argos=argos, deepl_key="", nllb=FakeNLLB(fail=True))
        assert tr2.translate(["Some other text"], "en", "it") == ["[it] Some other text"]
        assert argos.calls == calls + 1
    # 3) budget di tempo esaurito: nessuna traduzione nuova
    with Store(":memory:") as st:
        tr3 = Translator(st.conn, Path("/x"), argos=FakeEngine(), deepl_key="", engine="argos", time_budget=-1)
        assert tr3.translate(["Hello"], "en", "it") == [None] and tr3.stats["skipped_time"] == 1


# --- archivio di sezione, pagine interne per ogni storia, aggiornamento ----------------------

def _arts_over_days():
    out = []
    for day in range(4):
        t = NOW - timedelta(days=day, hours=1)
        for k in range(3):
            out.append(Article(f"S{k}", f"S{k}", "geopolitica", f"Story {day}-{k} about Arvenia talks number {day * 10 + k}",
                               f"https://x.test/{day}/{k}", "Summary.", t - timedelta(minutes=k), lang="en"))
    return out


def test_build_library_groups_by_day_and_caps():
    from newsfeed.digest import build_library
    cfg = Config(settings=Settings(library_per_day=2, retention_days=3, translate=False),
                 sections=[Section("geopolitica", "G")], sources=[], root=Path("."))
    lib = build_library(cfg, _arts_over_days(), NOW, None)["geopolitica"]
    days = [st["day"] for st in lib]
    assert days == sorted(days, reverse=True)           # dal giorno più recente
    assert max(days.count(d) for d in set(days)) <= 2    # tetto per giorno
    assert len(set(days)) >= 3


def test_build_pages_prefers_feed_text_and_explains_missing(monkeypatch):
    from newsfeed.pages import build_pages
    from newsfeed.fulltext import page_id
    monkeypatch.setattr(fetch_mod.requests.Session, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rete")))
    cfg = Config(settings=Settings(full_text_max=0), sections=[Section("geopolitica", "G")], sources=[], root=Path("."))
    feed_art = Article("A", "A", "geopolitica", "T", "https://a.test/1", "", NOW, lang="en",
                       content="\n\n".join(["Paragrafo lungo con abbastanza testo per essere un articolo vero. " * 3] * 3))
    stories = [
        {"link": "https://a.test/1", "readable": True, "lang": "en", "headline_orig": "T"},          # testo nel feed
        {"link": "https://b.test/2", "readable": True, "lang": "en", "headline_orig": "T"},          # da scaricare (in coda)
        {"link": "https://c.test/3", "readable": False, "lang": "en", "headline_orig": "T"},         # a pagamento
        {"link": "https://news.google.com/rss/articles/x", "readable": True, "lang": "en", "headline_orig": "T"},
    ]
    with Store(":memory:") as st:
        pages = build_pages(cfg, st.conn, None, stories, {"https://a.test/1": feed_art}, NOW)
    v = {l: pages[page_id(l)] for l in [s["link"] for s in stories]}
    assert v["https://a.test/1"]["mode"] == "full" and v["https://a.test/1"]["source"] == "feed"
    assert v["https://b.test/2"]["reason"] == "queued"
    assert v["https://c.test/3"]["reason"] == "paywall"
    assert v["https://news.google.com/rss/articles/x"]["reason"] == "gnews"


def test_section_pages_and_refresh_button(tmp_path):
    pytest.importorskip("cryptography")
    from newsfeed.crypto import PageLocker
    from newsfeed.fulltext import page_id
    from newsfeed.render import render_site
    cfg, d, pages, pid, _, _ = _locked_site(tmp_path)
    cfg.settings.section_page_size = 2
    base = d["sections"][0]["stories"][0]
    lib_stories = []
    for i in range(5):
        st = json.loads(json.dumps(base))
        st.update(link=f"https://t.test/lib{i}", headline=f"Storia {i}", day=(NOW - timedelta(days=i // 2)).date().isoformat())
        st["articles"][0]["link"] = st["link"]
        lib_stories.append(st)
        pages[page_id(st["link"])] = {"mode": "summary", "reason": "robots", "blocks": [], "blocks_tr": None}
    sid = next(x.id for x in cfg.sections if not x.hidden)
    library = {sid: lib_stories}
    refresh = {"repo": "utente/daily-brief", "token": "segreto", "hours": 8}
    # sito pubblico: pagine di sezione sì, pagine interne e token no
    out = render_site([json.loads(json.dumps(d))], cfg, pages, None, library=json.loads(json.dumps(library)), refresh=refresh)
    sec = out / "sezione" / sid
    assert (sec / "index.html").exists() and (sec / "p3.html").exists() and not (out / "a").exists()
    html = (sec / "index.html").read_text()
    assert "Storia 0" in html and "Meno recenti" in html and "segreto" not in html and 'id="refresh"' in html
    assert f"sezione/{sid}/index.html" in (out / "index.html").read_text()
    # sito protetto: pagine interne per tutte le storie dell'archivio, motivo spiegato
    out = render_site([d], cfg, pages, PageLocker("pw", b"s" * 16, "Daily Brief"), library=library, refresh=refresh)
    assert len(list((out / "a").glob("*.html"))) == 6
    from newsfeed.render import render_article_page
    lib_stories[0]["_section"] = "G"
    art = render_article_page(lib_stories[0], d, pages[page_id(lib_stories[0]["link"])], cfg, pages)
    assert "Testo completo non disponibile" in art and "robots.txt" in art
