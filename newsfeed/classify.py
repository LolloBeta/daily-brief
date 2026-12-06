"""Classificazione di articoli e storie.

1. **Report e statistiche.** Paper, rapporti, bollettini e statistiche di banche centrali e agenzie non sono
   notizie: vanno nella sezione `reports_section` (Dati e statistiche) con l'etichetta "Analisi" (paper e
   rapporti) o "Dati" (comunicati statistici). Si riconoscono dalla fonte (`report_sources`), dall'indirizzo
   (/working-paper/, .pdf, /publications/…) o dal titolo ("Working Paper", "Bollettino", "Monatsbericht"…).
   Gli avvisi di routine (concorsi, cambi di riferimento, autorizzazioni a fusioni bancarie) vengono scartati.

2. **Editoriali.** Segnali in ordine di affidabilità:
   - indirizzo (/opinion/, /commento/, /meinung/, /tribune/…) o titolo ("Opinion:", "L'editoriale", "Kommentar");
   - analisi del testo (inglese, italiano, tedesco, francese, spagnolo; almeno 250 parole), su 1000 parole:
       punteggio = prima persona + 1,5 × espressioni prescrittive ("dovrebbe", "bisogna", "should") + 2 × domande
                   − verbi di attribuzione ("ha dichiarato", "secondo", "said", "laut")
     Le citazioni tra virgolette sono tolte prima di contare prima persona e prescrittive: in una cronaca
     "Dobbiamo agire", dice il ministro" non è un'opinione del giornale. Editoriale se punteggio ≥ 8.
     Ordini di grandezza attesi: cronaca −10…+3 (molte attribuzioni), commento +10…+30.

3. **Storie.** Dalla lunghezza dei testi delle testate che riportano la storia:
   - media < `short_story_chars` (2500 caratteri, ~400 parole) → "Breve": va bene il lancio d'agenzia;
   - altrimenti si preferisce la fonte più lunga leggibile nel sito, se è almeno 1,5 volte (e 1500 caratteri)
     più lunga di quella scelta di default; le fonti in italiano e inglese hanno un piccolo vantaggio
     (×1,25 e ×1,1: meno errori di traduzione); un editoriale non diventa la fonte di una notizia;
   - una fonte il cui testo è leggibile nel sito batte una che blocca la lettura automatica.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .models import Article

# --- report e statistiche ------------------------------------------------------------------
_REPORT_URL = re.compile(
    r"\.pdf(\?|#|$)|working[-_]?papers?|discussion[-_]?papers?|technical[-_]?papers?|occasional[-_]?papers?|"
    r"staff[-_]?(working|analytical|discussion|reports?)|/wp/|/wps?\d|/papers?/|/publications?/|/research/|"
    r"/statistic(s|al)?/|/statistiche/|/statistik/|/bulletin|/bollettino|financial[-_]stability|/reports?/|"
    r"/rapporti?/|feds?[-_]?notes|/monatsbericht|/ifdp|/pub/|/survey|/indagin|/temi-discussione|/qef/",
    re.I)
_REPORT_TITLE = re.compile(
    r"\b(working paper|discussion paper|staff (paper|note|report)|technical paper|occasional paper|research paper|"
    r"policy brief|economic bulletin|bulletin|survey|statistical|statistics|outlook|stability report|"
    r"policy report|annual report|quarterly report|at a glance|rapporto|relazione annuale|bollettino|indagine|"
    r"statistiche|temi di discussione|questioni di economia|monatsbericht|finanzstabilitätsbericht|statistik|"
    r"umfrage|rapport|enquête|statistiques|informe|encuesta|estadística)\b",
    re.I)
_ROUTINE = re.compile(
    r"\b(concors[oi]|selezione pubblica|bando|avviso di gara|graduatori[ae]|cambi di riferimento|"
    r"reference rates|vacanc(y|ies)|job opening|tender notice|gara d['’]appalto|"
    r"approval of (the )?applications?|announces approval of)\b",
    re.I)


def _matches(names: list[str], source: str) -> bool:
    s = source.lower()
    return any(n.lower() in s for n in names if n.strip())


def is_report(a: Article, report_sources: list[str] | None = None) -> bool:
    if report_sources and _matches(report_sources, a.source):
        return True
    return bool(_REPORT_URL.search(a.link) or _REPORT_TITLE.search(a.title_en or "")
                or _REPORT_TITLE.search(a.title))


def is_routine(a: Article) -> bool:
    return bool(_ROUTINE.search(a.title) or _ROUTINE.search(a.title_en or ""))


def route_institutional(articles: list[Article], from_sections: set[str], reports_section: str,
                        report_sources: list[str]) -> list[Article]:
    """Sposta paper e report istituzionali nella sezione dei dati, marca il tipo e scarta gli avvisi di routine.
    Idempotente: si può applicare più volte agli stessi articoli."""
    out = []
    for a in articles:
        if a.section in from_sections | {reports_section}:
            if is_routine(a):
                continue
            if a.section != reports_section and is_report(a, report_sources):
                a.section = reports_section
            if a.section == reports_section:
                a.kind = "report" if is_report(a, report_sources) else "dati"
        out.append(a)
    return out


# --- temi fuori ambito (sport) ---------------------------------------------------------------
# Alcuni feed generalisti (es. Asharq Al-Awsat, Al Jazeera) mescolano sport e politica. Punteggio su titolo e
# sommario (originale, traduzione italiana e inglese): termini inequivocabili 2 punti, termini sportivi generici
# 1 punto, un risultato tipo "102-88" 1 punto. Fuori ambito da 3 punti in su: un solo termine non basta (es.
# "inflation basket", "climate goal", "FIFA" in una notizia politica restano).
_SPORT_STRONG = re.compile(
    r"\b(nba|nfl|nhl|mlb|wnba|uefa|fifa|champions league|europa league|conference league|premier league|serie a|"
    r"la ?liga|bundesliga|ligue 1|formula (1|one|uno)|f1|motogp|grand prix|gran premio|grand slam|wimbledon|"
    r"roland garros|olympics?|olympic games|olimpiad[ie]|giochi olimpici|calcio|football club|tennis|golf|rugby|"
    r"cricket|basketball|pallacanestro|volleyball|pallavolo|ciclismo|tour de france|giro d['’]italia|super bowl|"
    r"world series|stanley cup|ufc|boxing|pugilato|atletica leggera|sci alpino|nuoto)\b", re.I)
_SPORT_WEAK = re.compile(
    r"\b(partita|partite|squadra|squadre|allenatore|coach|campionato|torneo|tournament|playoffs?|semifinal[ei]?|"
    r"quarterfinals?|quarti di finale|gol|goals?|attaccante|striker|centrocampista|midfielder|portiere|goalkeeper|"
    r"stadio|stadium|tifosi|medaglia d['’]oro|gold medal|football|calciatore|tennista|pilota)\b", re.I)
_SCORE = re.compile(r"(?<![\d.,/])\d{1,3}\s?[-–]\s?\d{1,3}(?![\d/%]|[.,]\d)")


def sport_score(texts: list[str]) -> int:
    text = " ".join(t for t in texts if t)
    strong = {m.group(0).lower() for m in _SPORT_STRONG.finditer(text)}
    weak = {m.group(0).lower() for m in _SPORT_WEAK.finditer(text)}
    return 2 * len(strong) + len(weak) + (1 if _SCORE.search(text) else 0)


def is_off_topic(texts: list[str], topics: list[str]) -> bool:
    return "sport" in topics and sport_score(texts) >= 3


# --- editoriali ----------------------------------------------------------------------------
_ED_URL = re.compile(
    r"/(opinions?|opinioni|commentary|comment|commentisfree|commenti|commento|op-?eds?|editorials?|editoriali?|"
    r"columns?|columnists?|idee|meinung|kommentare?|standpunkt|gastbeitrag|leitartikel|tribunes?|idees|"
    r"chroniques?|columna|columnistas|opiniao|opini[oó]n|mnenie|mneniya)(/|-|$)",
    re.I)
_ED_TITLE = re.compile(
    r"^(opinion|editorial|comment|column|op-ed|our view|the view|l['’]editoriale|editoriale|il commento|commento|"
    r"l['’]opinione|opinione|il punto|kommentar|meinung|gastbeitrag|leitartikel|éditorial|tribune|chronique|"
    r"opinión|tribuna)\s*[:|–—-]|[|–—-]\s*(opinion|editorial|comment|kommentar|meinung|opinión)\s*$",
    re.I)

_W = r"(?<![\w’'])({})(?![\w’'])"
_LEX = {
    "en": {
        "first": r"i|me|my|we|our",   # "us" escluso: si confonde con "US"
        "attr": r"said|says|told|according to|announced|reported|stated|added|confirmed",
        "modal": r"should|must|ought to|need to|needs to|it is time|we need|cannot afford|clearly|surely|of course",
    },
    "it": {
        "first": r"io|noi|nostro|nostra|nostri|nostre|credo|penso|ritengo|mi sembra|ci sembra",
        "attr": r"ha detto|ha dichiarato|hanno dichiarato|ha affermato|ha spiegato|ha annunciato|secondo|riferisce|"
                r"ha aggiunto|fa sapere|ha confermato|si legge",
        "modal": r"dovrebbe|dovrebbero|bisogna|occorre|serve che|è tempo|è ora di|ovviamente|evidentemente|"
                 r"non si può|sarebbe bene",
    },
    "de": {
        "first": r"ich|mir|mich|mein\w*|wir|uns|unser\w*",
        "attr": r"sagte|sagten|erklärte|erklärten|laut|teilte|kündigte|berichtete|so der|so die|bestätigte",
        "modal": r"sollte|sollten|muss|müssen|man muss|es ist zeit|offensichtlich|natürlich",
    },
    "fr": {
        "first": r"je|moi|mon|ma|mes|nous|notre|nos",
        "attr": r"a déclaré|a dit|selon|a annoncé|a affirmé|a ajouté|a indiqué|ont déclaré|a confirmé",
        "modal": r"devrait|devraient|il faut|doit|doivent|il est temps|évidemment",
    },
    "es": {
        "first": r"yo|mi|mis|nosotros|nuestro|nuestra|nuestros|nuestras|creo",
        "attr": r"dijo|afirmó|según|anunció|declaró|aseguró|añadió|indicó|confirmó",
        "modal": r"debería|deberían|hay que|debe|deben|es hora de|evidentemente",
    },
}
_LEX_RE = {lang: {k: re.compile(_W.format(v), re.I) for k, v in d.items()} for lang, d in _LEX.items()}
_QUOTED = re.compile(r"“[^”]{0,600}”|«[^»]{0,600}»|„[^“”]{0,600}[“”]|\"[^\"]{0,600}\"")
EDITORIAL_THRESHOLD = 8.0
MIN_WORDS = 250


def editorial_score(text: str, lang: str) -> float | None:
    """Punteggio linguistico (per 1000 parole) o None se la lingua non è coperta o il testo è troppo corto."""
    lex = _LEX_RE.get(lang or "en")
    words = len(text.split())
    if lex is None or words < MIN_WORDS:
        return None
    unquoted = _QUOTED.sub(" ", text)
    k = 1000 / words
    first = len(lex["first"].findall(unquoted)) * k
    modal = len(lex["modal"].findall(unquoted)) * k
    attr = len(lex["attr"].findall(text)) * k
    questions = unquoted.count("?") * k
    return first + 1.5 * modal + 2 * questions - attr


def editorial_signals(link: str, title: str, text: str, lang: str) -> tuple[bool, str]:
    """(è un editoriale?, motivo)."""
    if _ED_URL.search(link or ""):
        return True, "indirizzo"
    if _ED_TITLE.search((title or "").strip()):
        return True, "titolo"
    sc = editorial_score(text or "", lang)
    if sc is not None and sc >= EDITORIAL_THRESHOLD:
        return True, f"testo ({sc:.0f})"
    return False, "" if sc is None else f"testo ({sc:.0f})"


# --- profili dei testi ---------------------------------------------------------------------
@dataclass
class Profile:
    chars: int                 # lunghezza del testo leggibile nel sito (0 se non disponibile)
    status: str                # feed | ok | robots | http_403 | short | not_html | …
    editorial: bool = False
    why: str = ""

    @property
    def readable(self) -> bool:
        return self.chars > 0


def news_sections(cfg) -> set[str]:
    """Sezioni di notizie (ordinate per copertura): solo lì "Commento" distingue qualcosa. Nelle sezioni di
    analisi, istituzioni e dati quasi tutto è analisi o comunicato, e i sondaggi (Pew…) davano falsi positivi."""
    return {sec.id for sec in cfg.sections if sec.rank == "coverage"}


def profile_from_text(a: Article, text: str, status: str, news: set[str] | None = None) -> Profile:
    ed, why = editorial_signals(a.link, a.title, text, a.lang)
    if news is not None and a.section not in news:
        ed = False
    return Profile(len(text), status, ed, why)


def load_profiles(conn, articles: list[Article], news: set[str] | None = None) -> dict[str, Profile]:
    """Profili dei testi già noti: dal feed (content:encoded) o dalla cache delle pagine scaricate."""
    out: dict[str, Profile] = {}
    by_link = {a.link: a for a in articles}
    for a in articles:
        if a.content:
            out[a.link] = profile_from_text(a, a.content, "feed", news)
    try:
        rows = conn.execute("SELECT link, status, blocks FROM fulltext").fetchall()
    except Exception:  # tabella non ancora creata
        rows = []
    for link, status, blocks in rows:
        a = by_link.get(link)
        if a is None or link in out:
            continue
        if status == "ok":
            text = "\n\n".join(t for _, t in json.loads(blocks))
            out[link] = profile_from_text(a, text, "ok", news)
        else:
            out[link] = profile_from_text(a, "", status, news)
    return out


# --- scelta della fonte e tipo di storia ---------------------------------------------------
LANG_BONUS = {"it": 1.25, "en": 1.1}


def _eff(p: Profile, lang: str) -> float:
    return min(p.chars, 15000) * LANG_BONUS.get(lang, 1.0)


def better_lead(default: Article, pool: list[Article], profiles: dict[str, Profile]) -> Article:
    """Fra gli articoli leggibili gratis (pool), sceglie la fonte più completa al posto di quella di default
    quando i testi misurati lo giustificano. Senza misure, resta quella di default."""
    known = [a for a in pool if a.link in profiles and profiles[a.link].readable]
    if not known:
        return default
    base = profiles.get(default.link)
    news = [a for a in known if not profiles[a.link].editorial]
    base_is_ed = base is not None and (base.editorial or _ED_URL.search(default.link) is not None)
    cands = news or ([] if not base_is_ed else known)
    if not cands:
        return default
    best = max(cands, key=lambda a: (_eff(profiles[a.link], a.lang), a.weight))
    if best is default:
        return default
    if base is None or not base.readable or (base_is_ed and not profiles[best.link].editorial):
        return best
    b, c = profiles[best.link].chars, base.chars
    if _eff(profiles[best.link], best.lang) >= max(1.5 * _eff(base, default.lang), _eff(base, default.lang) + 1500) \
            and b >= c + 1500:
        return best
    return default


KIND_LABELS = {"analisi": "Analisi", "dati": "Dati", "commento": "Commento", "breve": "Breve",
               "approfondimento": "Approfondimento"}


def story_kind(articles: list[Article], lead: Article, profiles: dict[str, Profile],
               short_chars: int) -> tuple[str | None, int | None, int | None]:
    """(tipo, caratteri del testo principale, media dei caratteri delle testate misurate)."""
    if lead.kind == "report":
        kind = "analisi"
    elif lead.kind == "dati":
        kind = "dati"
    else:
        kind = None
    p = profiles.get(lead.link)
    lens = [profiles[a.link].chars for a in articles if a.link in profiles and profiles[a.link].readable]
    avg = round(sum(lens) / len(lens)) if lens else None
    if kind is None:
        if p is not None and p.editorial:
            kind = "commento"
        elif avg is not None:
            kind = "breve" if avg < short_chars and max(lens) < short_chars * 1.6 else (
                "approfondimento" if p is not None and p.chars >= short_chars * 1.6 else None)
    return kind, (p.chars if p is not None and p.readable else None), avg


def reading_minutes(chars: int | None) -> int | None:
    """~200 parole al minuto, ~5,5 caratteri per parola (spazi compresi)."""
    return max(1, round(chars / 1100)) if chars else None
