"""Raggruppamento degli articoli in "storie" e ranking.

Idea: la stessa notizia coperta da più testate indipendenti è, con buona probabilità,
più rilevante di una notizia coperta da una sola. Il numero di testate distinte che
coprono una storia è quindi il segnale principale del ranking (vedi README per la formula).

Similarità tra due articoli A e B = coseno tra vettori binari di token pesati con IDF:

    sim(A, B) = Σ_{t ∈ A∩B} idf(t)² / sqrt(Σ_{t ∈ A} idf(t)² · Σ_{t ∈ B} idf(t)²),    idf(t) = ln(1 + N / df(t))

dove N è il numero di articoli nella finestra e df(t) quanti di essi contengono il token t.
I token rari (nomi propri, luoghi, istituzioni) pesano molto; quelli frequenti ("says", "new") poco.

La similarità è calcolata due volte: sui soli titoli e su titolo+sommario (i sommari di testate
diverse divergono molto e "diluiscono" la sovrapposizione). Due articoli vengono uniti se
    sim_titolo ≥ soglia (con almeno 2 token in comune)   oppure   sim_completa ≥ soglia,
salvo veto per entità incompatibili (es. due banche centrali diverse nei titoli).
Prima del confronto i token vengono normalizzati (sinonimi, demonimi → paese, "Federal Reserve" → fed).
Le coppie vengono unite in ordine di similarità decrescente; due gruppi già formati si uniscono solo se i loro
centroidi hanno coseno ≥ coherence × soglia (default 0.6 × 0.30). Senza questo controllo, con migliaia di articoli,
il single-linkage crea "catene" (A≈B≈C≈D con A e D estranei): su 4.500 testi casuali il gruppo più grande
passava da 552 articoli a 3, a parità di precisione/recall sul set etichettato.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from .models import Article, Section

STOPWORDS = set(
    """
    a about above after again against all also am an and any are as at be because been before being below between both but by
    can could did do does doing down during each few for from further had has have having he her here hers herself him himself
    his how i if in into is it its itself just me more most my myself no nor not now of off on once only or other our ours out
    over own same she should so some such than that the their theirs them themselves then there these they this those through to
    too under until up very was we were what when where which while who whom why will with would you your yours yourself
    says said say new news live latest update updates report reports reported amid after over year years week weeks day days
    today yesterday tomorrow first last one two three back make makes made could may might set get gets take takes us its
    how what why video watch analysis opinion explainer here's
    il lo la i gli le un uno una di del dello della dei degli delle da dal dallo dalla dai dagli dalle in nel nello nella nei
    negli nelle su sul sullo sulla sui sugli sulle con per tra fra e ed o ma se che chi cui non piu più come anche ancora gia già
    al allo alla ai agli alle è sono stato stata stati essere ha hanno ad dopo prima oggi ieri domani anni anno ecco cosa
    der die das den dem des ein eine einen einem einer und oder aber nicht mit von zu zum zur auf aus bei nach vor
    für über unter ist sind wird werden hat haben sich auch noch nur wie was wer
    le la les un une des du de et ou mais pas avec pour par sur dans est sont été être a ont qui que quoi ce cette ces
    """.split()
)
_TOKEN = re.compile(r"[a-z0-9]+")

# Normalizzazioni di dominio: testate diverse chiamano la stessa cosa in modi diversi
# ("Federal Reserve"/"Fed", "Beijing"/"China", "holds"/"unchanged"). Estendibile a piacere.
PHRASES = {
    "federal reserve": "fed", "european central bank": "ecb", "bank of england": "boe", "bank of japan": "boj",
    "european union": "eunion", "united states": "usa", "u.s.": "usa", "united kingdom": "gbr", "u.k.": "gbr",
    "white house": "whitehouse", "interest rates": "rate", "interest rate": "rate", "rare earths": "rareearth",
    "rare earth": "rareearth", "middle east": "mideast", "brent crude": "oil", "crude oil": "oil", "gaza strip": "gaza",
    "banca centrale europea": "ecb", "unione europea": "eunion", "stati uniti": "usa", "tassi d'interesse": "rate",
    "north korea": "northkorea", "south korea": "southkorea", "saudi arabia": "saudiarabia", "south africa": "southafrica",
    "sri lanka": "srilanka", "czech republic": "czechia", "united arab emirates": "uae", "new zealand": "newzealand",
    "corea del nord": "northkorea", "corea del sud": "southkorea", "arabia saudita": "saudiarabia", "regno unito": "gbr",
}
SYNONYMS = {
    # demonimi/metonimie → paese
    "american": "usa", "america": "usa", "washington": "usa", "british": "gbr", "britain": "gbr", "london": "gbr",
    "chinese": "china", "beijing": "china", "russian": "russia", "moscow": "russia", "kremlin": "russia",
    "ukrainian": "ukraine", "german": "germany", "berlin": "germany", "french": "france", "paris": "france",
    "italian": "italy", "rome": "italy", "japanese": "japan", "tokyo": "japan", "israeli": "israel",
    "iranian": "iran", "tehran": "iran", "indian": "india", "european": "eunion", "brussels": "eunion",
    "palestinian": "palestine", "turkish": "turkey", "saudi": "saudiarabia", "taiwanese": "taiwan",
    "korean": "southkorea", "seoul": "southkorea", "pyongyang": "northkorea", "spanish": "spain", "polish": "poland",
    "dutch": "netherlands", "greek": "greece", "swiss": "switzerland", "canadian": "canada", "mexican": "mexico",
    "brazilian": "brazil", "argentine": "argentina", "venezuelan": "venezuela", "syrian": "syria", "lebanese": "lebanon",
    "egyptian": "egypt", "pakistani": "pakistan", "afghan": "afghanistan", "hungarian": "hungary", "serbian": "serbia",
    "georgian": "georgia", "armenian": "armenia", "belarusian": "belarus", "nigerian": "nigeria", "kenyan": "kenya",
    "ethiopian": "ethiopia", "sudanese": "sudan", "yemeni": "yemen", "iraqi": "iraq", "qatari": "qatar",
    "germania": "germany", "francia": "france", "spagna": "spain", "cina": "china", "giappone": "japan", "russia": "russia",
    "ucraina": "ukraine", "iran": "iran", "israele": "israel", "turchia": "turkey", "india": "india", "italia": "italy",
    "deutschland": "germany", "frankreich": "france", "allemagne": "germany", "chine": "china", "russie": "russia",
    "italien": "italy", "italie": "italy", "ukraine": "ukraine",
    "federal": "fed", "powell": "fed", "lagarde": "ecb",
    # verbi/termini tipici di economia e geopolitica
    "unchanged": "hold", "steady": "hold", "holds": "hold", "pause": "hold", "pauses": "hold",
    "raises": "hike", "raise": "hike", "hikes": "hike", "lifts": "hike", "lift": "hike",
    "cuts": "cut", "lowers": "cut", "lower": "cut", "slashes": "cut",
    "shrinks": "contract", "shrink": "contract", "contracts": "contract", "contraction": "contract",
    "jumps": "rise", "climbs": "rise", "rises": "rise", "surges": "rise", "soars": "rise", "gains": "rise",
    "falls": "fall", "drops": "fall", "slides": "fall", "plunges": "fall", "tumbles": "fall", "sinks": "fall",
    "negotiations": "talk", "negotiation": "talk", "talks": "talk", "truce": "ceasefire",
    "restrictions": "curb", "restriction": "curb", "curbs": "curb", "controls": "curb",
    "duties": "tariff", "levies": "tariff", "dazi": "tariff", "economic": "economy", "cpi": "inflation",
    "inflazione": "inflation", "tassi": "rate", "sanzioni": "sanction",
}


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _stem(tok: str) -> str:
    # stemming minimale (inglese): plurali e genitivi. Volutamente conservativo.
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


_US = re.compile(r"\bU\.?S\.?(?=\W|$)")
_UK = re.compile(r"\bU\.?K\.?(?=\W|$)")
_EU = re.compile(r"\b(?:EU|UE)\b")


def tokenize(text: str) -> list[str]:
    # sigle maiuscole prima del lowercase: "US" (paese) ≠ "us" (pronome)
    text = _EU.sub(" eunion ", _UK.sub(" gbr ", _US.sub(" usa ", text)))
    text = _strip_accents(text.lower()).replace("’", "'") + " "
    text = text.replace("'s ", " ")
    for phrase, repl in PHRASES.items():
        if phrase in text:
            text = text.replace(phrase, f" {repl} ")
    out = []
    for t in _TOKEN.findall(text):
        t = SYNONYMS.get(t, t)
        if t in STOPWORDS:
            continue
        if t.isdigit() and len(t) != 4:  # tieni gli anni ("2026"), scarta numeri sciolti
            continue
        if len(t) < 3 and not any(c.isdigit() for c in t):  # tieni "g7", "g20"
            continue
        out.append(_stem(t))
    return out


@dataclass
class Story:
    articles: list[Article]
    section: str
    score: float = 0.0
    lead: Article = field(init=False)

    def __post_init__(self):
        self.articles.sort(key=lambda a: a.published)
        # titolo "rappresentativo": fonte col peso maggiore; a parità, la prima ad averla pubblicata
        self.lead = max(self.articles, key=lambda a: (a.role == "news", a.weight, -a.published.timestamp()))

    @property
    def outlets(self) -> list[str]:
        return list(dict.fromkeys(a.outlet for a in self.articles))

    @property
    def first_published(self) -> datetime:
        return self.articles[0].published

    @property
    def last_published(self) -> datetime:
        return self.articles[-1].published

    @property
    def image(self) -> str | None:
        if self.lead.image:
            return self.lead.image
        return next((a.image for a in sorted(self.articles, key=lambda a: -a.weight) if a.image), None)

    @property
    def summary(self) -> str:
        if self.lead.summary:
            return self.lead.summary
        return max((a.summary for a in self.articles), key=len, default="")


class _UnionFind:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


# Entità "mutuamente esclusive": titoli che nominano banche centrali diverse, o paesi diversi, e nessuno in comune
# non vengono mai uniti — i titoli sulle decisioni di politica monetaria sono quasi identici
# ("X holds rates steady as inflation cools") e senza questo veto Fed e BCE finirebbero insieme.
COUNTRIES = frozenset("""
    afghanistan albania algeria angola argentina armenia australia austria azerbaijan bahrain bangladesh belarus belgium
    bolivia bosnia brazil bulgaria cambodia cameroon canada chad chile china colombia congo croatia cuba cyprus czechia
    denmark ecuador egypt eritrea estonia ethiopia finland france gabon gaza georgia germany ghana greece guatemala guinea
    haiti honduras hungary iceland india indonesia iran iraq ireland israel italy japan jordan kazakhstan kenya kosovo
    kuwait kyrgyzstan laos latvia lebanon libya lithuania luxembourg madagascar malaysia mali malta mexico moldova mongolia
    montenegro morocco mozambique myanmar namibia nepal netherlands nicaragua niger nigeria northkorea norway oman pakistan
    palestine panama paraguay peru philippines poland portugal qatar romania russia rwanda saudiarabia senegal serbia
    singapore slovakia slovenia somalia southafrica southkorea spain srilanka sudan sweden switzerland syria taiwan
    tajikistan tanzania thailand tunisia turkey turkmenistan uganda ukraine uae gbr usa uruguay uzbekistan venezuela vietnam
    yemen zambia zimbabwe greenland eunion
    """.split())
EXCLUSIVE_GROUPS = [
    frozenset({"fed", "ecb", "boe", "boj", "pboc", "snb", "rba", "rbnz", "rbi", "bundesbank", "bankitalia", "riksbank", "norge"}),
    # titoli che nominano paesi diversi e nessuno in comune ("UK inflation falls" / "US inflation falls")
    COUNTRIES,
]


def _conflict(a: frozenset[str], b: frozenset[str]) -> bool:
    for group in EXCLUSIVE_GROUPS:
        ga, gb = a & group, b & group
        if ga and gb and not (ga & gb):
            return True
    return False


def cluster(articles: list[Article], threshold: float = 0.30, max_df_ratio: float = 0.05,
            coherence: float = 0.6, use_summary: bool = True) -> list[list[Article]]:
    """Raggruppa articoli simili. Ritorna una lista di gruppi (liste di articoli)."""
    n = len(articles)
    if n == 0:
        return []
    # per gli articoli non inglesi si usa la traduzione inglese del titolo (se disponibile): così la stessa notizia
    # in lingue diverse finisce nella stessa storia. Il sommario si usa solo se è in inglese.
    titles = [frozenset(tokenize(a.title_en or a.title)) for a in articles]
    # sommari "boilerplate" (lo stesso testo su 3+ articoli della stessa fonte, es. "Read more on…") non dicono
    # nulla: si ignorano. Lo stesso sommario su fonti diverse invece (testo d'agenzia ripreso) è un buon segnale.
    boiler = {k for k, c in Counter((a.source, a.summary) for a in articles if a.summary).items() if c >= 3}
    feats = [titles[i] | frozenset(tokenize(a.summary)[:25])
             if use_summary and a.lang in ("", "en") and (a.source, a.summary) not in boiler else titles[i]
             for i, a in enumerate(articles)]
    df = Counter(t for f in feats for t in f)
    idf2 = {t: math.log(1 + n / c) ** 2 for t, c in df.items()}
    norm_t = [math.sqrt(sum(idf2[t] for t in f)) for f in titles]
    norm_f = [math.sqrt(sum(idf2[t] for t in f)) for f in feats]

    def cos(a, b, na, nb):
        if not na or not nb:
            return 0.0
        return sum(idf2[t] for t in a & b) / (na * nb)

    # indice invertito: candidati = coppie che condividono almeno un token "informativo"
    # (i token presenti in più del 5% degli articoli non generano candidati: non distinguono nulla)
    max_df = max(25, int(max_df_ratio * n))  # su corpora piccoli non escludere nulla
    index: dict[str, list[int]] = defaultdict(list)
    for i, f in enumerate(feats):
        for t in f:
            if df[t] <= max_df:
                index[t].append(i)

    # 1) archi: coppie con similarità ≥ soglia
    edges: list[tuple[float, int, int]] = []
    for i in range(n):
        cands: set[int] = set()
        for t in feats[i]:
            post = index.get(t)
            if post:
                cands.update(j for j in post if j > i)
        for j in cands:
            if _conflict(titles[i], titles[j]):
                continue
            sim_t = cos(titles[i], titles[j], norm_t[i], norm_t[j]) if len(titles[i] & titles[j]) >= 2 else 0.0
            sim = max(sim_t, cos(feats[i], feats[j], norm_f[i], norm_f[j]))
            if sim >= threshold:
                edges.append((sim, i, j))

    # 2) unione per similarità decrescente con controllo di coerenza: due gruppi già formati si uniscono solo se
    #    i loro centroidi (somma dei vettori dei membri) sono simili. Evita le "catene" del single-linkage
    #    (A≈B, B≈C, C≈D ... con A e D che non c'entrano nulla), frequenti con migliaia di articoli.
    uf = _UnionFind(n)
    idf = {t: math.sqrt(v) for t, v in idf2.items()}
    centroid: dict[int, Counter] = {}
    size = [1] * n

    def vec(k: int) -> Counter:
        if k not in centroid:
            centroid[k] = Counter({t: idf[t] for t in feats[k]})
        return centroid[k]

    def ccos(a: Counter, b: Counter) -> float:
        if len(a) > len(b):
            a, b = b, a
        num = sum(w * b[t] for t, w in a.items() if t in b)
        return num / math.sqrt(sum(w * w for w in a.values()) * sum(w * w for w in b.values())) if num else 0.0

    for sim, i, j in sorted(edges, reverse=True):
        ri, rj = uf.find(i), uf.find(j)
        if ri == rj:
            continue
        if size[ri] > 1 or size[rj] > 1:
            if ccos(vec(ri), vec(rj)) < coherence * threshold:
                continue
        merged = vec(ri) + vec(rj)
        uf.union(ri, rj)
        root = uf.find(ri)
        centroid.pop(ri, None), centroid.pop(rj, None)
        centroid[root] = merged
        size[root] = size[ri] + size[rj]

    groups: dict[int, list[Article]] = defaultdict(list)
    for i, a in enumerate(articles):
        groups[uf.find(i)].append(a)
    return list(groups.values())


def _majority_section(arts: list[Article], sections: list[Section]) -> str:
    """Sezione col maggior peso tra gli articoli; a parità vince la sezione con `priority` più alta.
    I feed generalisti (role=support) non votano: confermano la copertura ma non decidono la sezione."""
    voters = [a for a in arts if a.role != "support"] or arts
    votes: Counter[str] = Counter()
    for a in voters:
        votes[a.section] += a.weight
    return max(sections, key=lambda s: (votes.get(s.id, 0.0), s.priority)).id


def score_story(story: Story, now: datetime, half_life_hours: float) -> float:
    """Σ_{testate distinte} peso × 0.5^(età/emivita), con età = ore dall'articolo più recente."""
    weight_by_outlet: dict[str, float] = {}
    for a in story.articles:
        weight_by_outlet[a.outlet] = max(weight_by_outlet.get(a.outlet, 0.0), a.weight)
    age_h = max(0.0, (now - story.last_published).total_seconds() / 3600)
    return sum(weight_by_outlet.values()) * 0.5 ** (age_h / half_life_hours)


def build_stories(
    articles: list[Article],
    sections: list[Section],
    now: datetime,
    threshold: float,
    half_life_hours: float,
    max_per_section: int | dict[str, int],
    coherence: float = 0.6,
    keep=None,
    max_per_outlet: dict[str, int | None] | None = None,
) -> dict[str, list[Story]]:
    """Le sezioni "coverage" vengono raggruppate insieme (una notizia può stare in un feed di politica e in uno
    di economia); ogni sezione "recency" (istituzioni, dati, analisi) è raggruppata a parte, così un comunicato o
    un'analisi non viene assorbito da una storia di cronaca."""
    by_id = {s.id: s for s in sections}
    coverage_ids = [s.id for s in sections if s.rank == "coverage"]
    cov_sections = [by_id[i] for i in coverage_ids]

    stories: list[Story] = []
    cov_articles = [a for a in articles if a.section in coverage_ids]
    for g in cluster(cov_articles, threshold, coherence=coherence):
        if all(a.role == "support" for a in g):
            continue  # solo feed generalisti: fuori tema (cronaca, sport...) o non confermato
        stories.append(Story(articles=g, section=_majority_section(g, cov_sections)))
    # nelle sezioni "recency" (comunicati, dati, analisi) si uniscono solo titoli quasi identici,
    # es. lo stesso comunicato pubblicato in due feed dello stesso ente
    for sec in sections:
        if sec.rank == "recency":
            for g in cluster([a for a in articles if a.section == sec.id], max(0.6, 2 * threshold),
                             coherence=1.0, use_summary=False):
                stories.append(Story(articles=g, section=sec.id))
    if keep is not None:  # filtro editoriale (es. articoli a pagamento con titolo "teaser"), prima del limite
        stories = [st for st in stories if keep(st)]
    for st in stories:
        st.score = score_story(st, now, half_life_hours)

    by_section: dict[str, list[Story]] = {s.id: [] for s in sections}
    for st in stories:
        by_section[st.section].append(st)
    for sec in sections:
        items = by_section[sec.id]
        if sec.rank == "recency":
            items.sort(key=lambda s: s.last_published, reverse=True)
        else:
            items.sort(key=lambda s: (s.score, s.last_published), reverse=True)
        cap = max_per_section.get(sec.id, 15) if isinstance(max_per_section, dict) else max_per_section
        per_outlet = (max_per_outlet or {}).get(sec.id)
        if per_outlet:
            seen: dict[str, int] = {}
            kept = []
            for st in items:
                o = st.lead.outlet
                if seen.get(o, 0) < per_outlet:
                    kept.append(st)
                    seen[o] = seen.get(o, 0) + 1
            items = kept
        by_section[sec.id] = items[:cap]
    return by_section
