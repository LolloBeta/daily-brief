"""Traduzione automatica di titoli e sommari.

Due motori:

* **Argos** (predefinito): modelli open source che girano in locale con CTranslate2. Gratis, nessun account,
  nessun limite. Un modello per coppia di lingue (~100 MB), scaricato al primo uso in `models/` e poi riusato.
  Le coppie esistono quasi solo da/verso l'inglese: de→it passa per de→en→it.
* **DeepL** (facoltativo, qualità migliore): si attiva se la variabile d'ambiente DEEPL_API_KEY è impostata.
  Il piano gratuito ha 500.000 caratteri al mese: si usa solo per i testi mostrati nella pagina (titoli e
  sommari tradotti in italiano), fino a `deepl_monthly_budget`; oltre, si torna ad Argos.

Ogni traduzione viene salvata nel database (tabella `translations`): lo stesso titolo non viene mai tradotto due
volte, quindi il secondo giro della giornata traduce solo gli articoli nuovi.

Usi:
  1. titolo → inglese per tutti gli articoli non inglesi: serve solo al raggruppamento, così la stessa notizia
     in tedesco, italiano e inglese finisce nella stessa storia;
  2. titoli e sommari mostrati → lingua di lettura (italiano).
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import shutil
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

log = logging.getLogger(__name__)

ARGOS_INDEX = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
LANG_NAMES = {
    "en": "inglese", "it": "italiano", "de": "tedesco", "fr": "francese", "es": "spagnolo", "pt": "portoghese",
    "ru": "russo", "uk": "ucraino", "pl": "polacco", "zh": "cinese", "ja": "giapponese", "ar": "arabo",
    "fa": "persiano", "he": "ebraico", "tr": "turco", "nl": "olandese", "ko": "coreano", "el": "greco",
}
# Fine frase: punto/esclamativo/interrogativo seguiti da spazio; in cinese e giapponese anche senza spazio.
_SENT = re.compile(r"(?<=[.!?؟])\s+|(?<=[。！？])\s*")
_OPEN_Q, _CLOSE_Q = "“«„", "”»"
MAX_PIECE = 350  # frasi più lunghe si spezzano su ; o , (i modelli rendono male le frasi lunghissime)


class TranslationUnavailable(RuntimeError):
    pass


def lang_name(code: str) -> str:
    return LANG_NAMES.get((code or "").lower(), code or "lingua sconosciuta")


def from_lang(code: str) -> str:
    """"dal tedesco", "dall'inglese"."""
    name = lang_name(code)
    return f"dall'{name}" if name[:1] in "aeiou" else f"dal {name}"


def _inside_quote(prefix: str) -> bool:
    opened = sum(prefix.count(c) for c in _OPEN_Q) - sum(prefix.count(c) for c in _CLOSE_Q)
    return opened > 0 or prefix.count('"') % 2 == 1


def split_sentences(text: str) -> list[str]:
    """Frasi, senza spezzare dentro un virgolettato; le frasi troppo lunghe si dividono su ; o ,."""
    text = text or ""
    parts, start = [], 0
    for m in _SENT.finditer(text):
        if m.end() == len(text) or _inside_quote(text[start:m.start()]):
            continue
        parts.append(text[start:m.start()].strip())
        start = m.end()
    parts.append(text[start:].strip())
    out = []
    for p in parts:
        while len(p) > MAX_PIECE:
            cut = max(p.rfind("; ", 0, MAX_PIECE), p.rfind("；", 0, MAX_PIECE), p.rfind("，", 0, MAX_PIECE),
                      p.rfind(", ", 0, MAX_PIECE))
            if cut < MAX_PIECE // 3:
                break
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        out.append(p)
    out = [p for p in out if p]
    return out or ([text] if text else [])


# --- virgolettati: tradotti a parte e rimessi tra «» (i modelli tendono a perdere le virgolette) -----
_QUOTE = re.compile(r'"([^"]{8,600})"|“([^”]{8,600})”|«\s*([^»]{8,600}?)\s*»|„([^“”]{8,600})[“”]')


def quote_segments(sentence: str) -> list[tuple[str, str]]:
    """[("t", testo), ("q", citazione), …]; un solo segmento "t" se non ci sono citazioni di almeno 2 parole."""
    segs, pos = [], 0
    for m in _QUOTE.finditer(sentence):
        inner = next(g for g in m.groups() if g is not None).strip()
        if len(inner.split()) < 2:
            continue
        before = sentence[pos:m.start()].strip()
        if before:
            segs.append(("t", before))
        segs.append(("q", inner))
        pos = m.end()
    rest = sentence[pos:].strip()
    if rest:
        segs.append(("t", rest))
    return segs if any(k == "q" for k, _ in segs) else [("t", sentence)]


def join_segments(segs: list[tuple[str, str]], tr: dict[str, str]) -> str:
    out = []
    for kind, text in segs:
        t = (tr.get(text) or text).strip()
        if kind == "q":
            t = t.strip('"“”«»„ ')
            tail = ""
            if t[-1:] in ",;:":  # in italiano la virgola va dopo la chiusura
                t, tail = t[:-1].rstrip(), t[-1]
            out.append(f"«{t}»{tail}")
        else:
            out.append(t)
    s = " ".join(out)
    return re.sub(r"\s+([,.;:!?])", r"\1", s)


def has_quotes(text: str) -> bool:
    return any(len(s) > 1 for s in (quote_segments(p) for p in split_sentences(text)))


# ---------------------------------------------------------------------------------------------
class ArgosEngine:
    """Esegue i modelli Argos con CTranslate2 (senza la libreria argostranslate, che richiede PyTorch)."""

    name = "argos"

    def __init__(self, models_dir: Path, beam_size: int = 2, timeout: float = 600):
        self.dir = Path(models_dir)
        self.beam_size = beam_size
        self.timeout = timeout
        self._index: list[dict] | None = None
        self._loaded: dict[tuple[str, str], tuple] = {}
        self._failed: set[tuple[str, str]] = set()

    # -- indice e download ---------------------------------------------------------------------
    def index(self) -> list[dict]:
        if self._index is None:
            self.dir.mkdir(parents=True, exist_ok=True)
            cached = self.dir / "index.json"
            if not cached.exists() or time.time() - cached.stat().st_mtime > 7 * 86400:
                try:
                    r = requests.get(ARGOS_INDEX, timeout=30)
                    r.raise_for_status()
                    cached.write_bytes(r.content)
                except requests.RequestException as exc:
                    if not cached.exists():
                        raise TranslationUnavailable(f"indice dei modelli non raggiungibile: {exc}") from exc
            self._index = json.loads(cached.read_text(encoding="utf-8"))
        return self._index

    def has_pair(self, src: str, tgt: str) -> bool:
        try:
            return any(p["from_code"] == src and p["to_code"] == tgt for p in self.index())
        except TranslationUnavailable:
            return (self.dir / f"{src}_{tgt}").exists()

    def _package_dir(self, src: str, tgt: str) -> Path:
        target = self.dir / f"{src}_{tgt}"
        found = next(target.rglob("metadata.json"), None) if target.exists() else None
        if found:
            return found.parent
        pkg = next((p for p in self.index() if p["from_code"] == src and p["to_code"] == tgt), None)
        if pkg is None:
            raise TranslationUnavailable(f"nessun modello {src}→{tgt}")
        url = next((u for u in pkg.get("links", []) if u.startswith("http")), None)
        if url is None:
            raise TranslationUnavailable(f"nessun link http per il modello {src}→{tgt}")
        log.info("Scarico il modello di traduzione %s→%s (%s)…", src, tgt, url)
        tmp = self.dir / f"{src}_{tgt}.download"
        try:
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            with zipfile.ZipFile(tmp) as zf:
                zf.extractall(target)
        except (requests.RequestException, zipfile.BadZipFile, OSError) as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise TranslationUnavailable(f"download del modello {src}→{tgt} fallito: {exc}") from exc
        finally:
            tmp.unlink(missing_ok=True)
        found = next(target.rglob("metadata.json"), None)
        if not found:
            raise TranslationUnavailable(f"pacchetto {src}→{tgt} senza metadata.json")
        return found.parent

    def _load(self, src: str, tgt: str):
        key = (src, tgt)
        if key in self._failed:
            raise TranslationUnavailable(f"modello {src}→{tgt} non disponibile")
        if key not in self._loaded:
            try:
                import ctranslate2

                root = self._package_dir(src, tgt)
                meta = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
                translator = ctranslate2.Translator(str(root / "model"), device="cpu", compute_type="auto")
                if (root / "sentencepiece.model").exists():
                    import sentencepiece as spm

                    sp = spm.SentencePieceProcessor(model_file=str(root / "sentencepiece.model"))
                    encode = lambda s, sp=sp: sp.encode(s, out_type=str)
                    decode = lambda toks, sp=sp: sp.decode_pieces(toks).replace("▁", " ").replace("_", " ")
                elif (root / "bpe.model").exists():
                    encode, decode = _bpe_codec(root / "bpe.model", src, tgt)
                else:
                    raise TranslationUnavailable(f"pacchetto {src}→{tgt}: tokenizer non riconosciuto")
                self._loaded[key] = (translator, encode, decode, meta.get("target_prefix", ""))
            except TranslationUnavailable:
                self._failed.add(key)
                raise
            except Exception as exc:  # modello corrotto, libreria mancante…
                self._failed.add(key)
                raise TranslationUnavailable(f"modello {src}→{tgt}: {exc}") from exc
        return self._loaded[key]

    # -- traduzione -----------------------------------------------------------------------------
    def _direct(self, texts: list[str], src: str, tgt: str) -> list[str]:
        translator, encode, decode, prefix = self._load(src, tgt)
        tokens = [encode(t) for t in texts]
        results = translator.translate_batch(
            tokens,
            target_prefix=[[prefix]] * len(tokens) if prefix else None,
            replace_unknowns=True,
            max_batch_size=1024,
            batch_type="tokens",
            beam_size=self.beam_size,
            length_penalty=0.2,
            max_decoding_length=256,
        )
        out = []
        for res in results:
            value = decode(res.hypotheses[0])
            if prefix and value.startswith(prefix):
                value = value[len(prefix):]
            out.append(html.unescape(value).strip())  # alcuni modelli producono &quot; ecc.
        return out

    def translate(self, texts: list[str], src: str, tgt: str) -> list[str]:
        if src == tgt or not texts:
            return list(texts)
        if self.has_pair(src, tgt):
            return self._direct(texts, src, tgt)
        if src != "en" and tgt != "en":  # perno sull'inglese
            return self._direct(self._direct(texts, src, "en"), "en", tgt)
        raise TranslationUnavailable(f"nessun modello {src}→{tgt}")


NLLB_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
NLLB_MODELS = {  # per il confronto (scripts/benchmark_translation.py)
    "600M": NLLB_REPO,
    "1.3B": "JustFrederik/nllb-200-distilled-1.3B-ct2-int8",
    "3.3B": "JustFrederik/nllb-200-3.3B-ct2-int8",
}
NLLB_FILES = ("config.json", "shared_vocabulary.txt", "sentencepiece.bpe.model", "model.bin")
NLLB_CODES = {
    "en": "eng_Latn", "it": "ita_Latn", "de": "deu_Latn", "fr": "fra_Latn", "es": "spa_Latn", "pt": "por_Latn",
    "ru": "rus_Cyrl", "uk": "ukr_Cyrl", "pl": "pol_Latn", "zh": "zho_Hans", "ja": "jpn_Jpan", "ar": "arb_Arab",
    "fa": "pes_Arab", "he": "heb_Hebr", "tr": "tur_Latn", "nl": "nld_Latn", "ko": "kor_Hang", "el": "ell_Grek",
}


class NLLBEngine:
    """NLLB-200 (Meta), versione distillata da 600M parametri, quantizzata int8 per CTranslate2.
    Traduce direttamente fra 200 lingue (tedesco→italiano senza passare dall'inglese) ed è nettamente migliore
    dei modelli Argos sulle lingue con alfabeti diversi. ~600 MB, scaricati da Hugging Face al primo uso.
    Licenza CC-BY-NC 4.0: uso personale, non commerciale."""

    name = "nllb"

    def __init__(self, models_dir: Path, beam_size: int = 2, repo: str = NLLB_REPO, threads: int = 0):
        # il modello predefinito resta in "nllb-600m" (cache esistente); gli altri in una cartella col nome del repo
        self.dir = Path(models_dir) / ("nllb-600m" if repo == NLLB_REPO else repo.split("/")[-1])
        self.repo, self.beam_size, self.threads = repo, beam_size, threads
        self._model = None
        self._failed: str | None = None

    def supports(self, src: str, tgt: str) -> bool:
        return src in NLLB_CODES and tgt in NLLB_CODES

    def _download(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        for name in NLLB_FILES:
            dest = self.dir / name
            if dest.exists() and dest.stat().st_size > 0:
                continue
            url = f"https://huggingface.co/{self.repo}/resolve/main/{name}"
            log.info("Scarico %s (%s)…", name, url)
            tmp = dest.with_suffix(dest.suffix + ".part")
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            tmp.rename(dest)

    def _load(self):
        if self._failed:
            raise TranslationUnavailable(self._failed)
        if self._model is None:
            try:
                import ctranslate2
                import sentencepiece as spm

                self._download()
                translator = ctranslate2.Translator(str(self.dir), device="cpu", compute_type="int8",
                                                    inter_threads=1, intra_threads=self.threads)
                sp = spm.SentencePieceProcessor(model_file=str(self.dir / "sentencepiece.bpe.model"))
                self._model = (translator, sp)
            except Exception as exc:
                self._failed = f"NLLB non disponibile: {exc}"
                raise TranslationUnavailable(self._failed) from exc
        return self._model

    def translate(self, texts: list[str], src: str, tgt: str) -> list[str]:
        if src == tgt or not texts:
            return list(texts)
        if not self.supports(src, tgt):
            raise TranslationUnavailable(f"NLLB: lingua non mappata {src}→{tgt}")
        translator, sp = self._load()
        s_code, t_code = NLLB_CODES[src], NLLB_CODES[tgt]
        out: list[str] = []
        # a blocchi, così una sola frase anomala non blocca tutto e la memoria resta contenuta
        for i in range(0, len(texts), 64):
            batch = texts[i:i + 64]
            sources = [[s_code] + sp.encode(nllb_normalize(t), out_type=str)[:400] + ["</s>"] for t in batch]
            longest = max(len(x) for x in sources)
            results = translator.translate_batch(
                sources, target_prefix=[[t_code]] * len(sources), beam_size=self.beam_size,
                max_batch_size=2048, batch_type="tokens", repetition_penalty=1.1, no_repeat_ngram_size=4,
                max_decoding_length=min(400, 3 * longest + 16))
            for res in results:
                toks = res.hypotheses[0]
                if toks and toks[0] == t_code:
                    toks = toks[1:]
                out.append(clean_unk(html.unescape(sp.decode(toks))))
        return out


# Caratteri che il vocabolario di NLLB non conosce: diventerebbero "⁇" (token sconosciuto) nella traduzione.
_NLLB_MAP = str.maketrans({"“": '"', "”": '"', "„": '"', "‟": '"', "«": '"', "»": '"', "‘": "'", "’": "'",
                           "‚": "'", "‛": "'", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "…": "...", "\u2011": "-"})
UNK = "\u2047"
PIVOT_VIA_EN = {"zh", "ja", "ko"}  # "⁇": così sentencepiece scrive un token sconosciuto


def nllb_normalize(text: str) -> str:
    return text.translate(_NLLB_MAP)


def clean_unk(text: str) -> str:
    text = text.replace(UNK, " ")
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    return " ".join(text.split())


def _bpe_codec(model_file: Path, src: str, tgt: str):
    from sacremoses.normalize import MosesPunctNormalizer
    from sacremoses.tokenize import MosesDetokenizer, MosesTokenizer

    from .vendor.apply_bpe import BPE

    tok, detok, norm = MosesTokenizer(src), MosesDetokenizer(tgt), MosesPunctNormalizer(src)
    with open(model_file, encoding="utf-8") as fh:
        bpe = BPE(fh)

    def encode(s: str) -> list[str]:
        t = " ".join(tok.tokenize(norm.normalize(s)))
        return bpe.segment_tokens(t.strip("\r\n ").split(" "))

    def decode(tokens: list[str]) -> str:
        return detok.detokenize(" ".join(tokens).replace("@@ ", "").split(" "))

    return encode, decode


# ---------------------------------------------------------------------------------------------
class DeepLEngine:
    name = "deepl"

    def __init__(self, key: str):
        self.key = key
        host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
        self.url = f"https://{host}/v2/translate"

    def translate(self, texts: list[str], src: str, tgt: str) -> list[str]:
        if not texts:
            return []
        out: list[str] = []
        for i in range(0, len(texts), 50):  # max 50 testi per richiesta
            batch = texts[i:i + 50]
            data = {"text": batch, "target_lang": tgt.upper()}
            if src:
                data["source_lang"] = src.upper()
            try:
                r = requests.post(self.url, json=data, timeout=30,
                                  headers={"Authorization": f"DeepL-Auth-Key {self.key}"})
            except requests.RequestException as exc:
                raise TranslationUnavailable(f"DeepL: {exc}") from exc
            if r.status_code == 400 and src:  # lingua di partenza non supportata: riprova con rilevamento automatico
                data.pop("source_lang")
                r = requests.post(self.url, json=data, timeout=30,
                                  headers={"Authorization": f"DeepL-Auth-Key {self.key}"})
            if r.status_code != 200:
                raise TranslationUnavailable(f"DeepL HTTP {r.status_code}: {r.text[:120]}")
            out += [html.unescape(t["text"]) for t in r.json()["translations"]]
        return out


# ---------------------------------------------------------------------------------------------
class Translator:
    """Facciata con cache su database. Non solleva mai: se un motore non è disponibile, restituisce None."""

    def __init__(self, conn, models_dir: Path, beam_size: int = 2, deepl_key: str | None = None,
                 deepl_budget: int = 450_000, argos: ArgosEngine | None = None, deepl: DeepLEngine | None = None,
                 engine: str = "nllb", nllb=None, time_budget: float | None = None):
        self.conn = conn
        self.argos = argos or ArgosEngine(models_dir, beam_size=beam_size)
        self.nllb = nllb if nllb is not None else (NLLBEngine(models_dir, beam_size=beam_size) if engine == "nllb" else None)
        key = deepl_key if deepl_key is not None else os.environ.get("DEEPL_API_KEY", "")
        self.deepl = deepl or (DeepLEngine(key) if key else None)
        self.deepl_budget = deepl_budget
        self.deadline = time.monotonic() + time_budget if time_budget else None
        self.stats = {"cached": 0, "nllb": 0, "argos": 0, "deepl": 0, "failed": 0, "skipped_time": 0}
        self.unavailable: dict[str, str] = {}  # "src→tgt" -> motivo

    @property
    def accepted(self) -> tuple[str, ...]:
        """Traduzioni in cache fatte con un motore peggiore di quello scelto vengono rifatte, finché quello
        scelto funziona; se NLLB non è disponibile, vanno bene anche quelle di Argos."""
        if self.nllb is not None and not getattr(self.nllb, "_failed", None):
            return ("deepl", "nllb")
        return ("deepl", "nllb", "argos")

    def out_of_time(self) -> bool:
        return self.deadline is not None and time.monotonic() > self.deadline

    def cached(self, texts: list[str], src: str, tgt: str) -> list[str | None]:
        """Solo cache, nessuna traduzione nuova (per i testi a bassa priorità)."""
        src, tgt = (src or "").lower(), tgt.lower()
        if not src or src == tgt:
            return list(texts)
        done = self._get(src, tgt, list(dict.fromkeys(t for t in texts if t)))
        return [done.get(t) for t in texts]

    # -- cache ------------------------------------------------------------------------------------
    def _get(self, src: str, tgt: str, texts: list[str]) -> dict[str, str]:
        found = {}
        for i in range(0, len(texts), 500):
            chunk = texts[i:i + 500]
            q = ",".join("?" * len(chunk))
            eng = ",".join("?" * len(self.accepted))
            for text, result in self.conn.execute(
                    f"SELECT text, result FROM translations WHERE src=? AND tgt=? AND engine IN ({eng}) "
                    f"AND text IN ({q})", [src, tgt, *self.accepted, *chunk]):
                if UNK in (result or ""):  # traduzioni vecchie con token sconosciuti: si rifanno
                    continue
                if "«" not in (result or "") and has_quotes(text):  # vecchie, con le citazioni perse
                    continue
                found[text] = result
        return found

    def _put(self, src: str, tgt: str, pairs: list[tuple[str, str]], engine: str) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.conn.executemany(
            "INSERT OR REPLACE INTO translations (src, tgt, text, result, engine, created) VALUES (?, ?, ?, ?, ?, ?)",
            [(src, tgt, t, r, engine, now) for t, r in pairs])
        self.conn.commit()

    def _deepl_room(self, chars: int) -> bool:
        if not self.deepl:
            return False
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        row = self.conn.execute("SELECT chars FROM usage WHERE month=? AND engine='deepl'", (month,)).fetchone()
        return (row[0] if row else 0) + chars <= self.deepl_budget

    def _count_deepl(self, chars: int) -> None:
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        self.conn.execute("INSERT INTO usage (month, engine, chars) VALUES (?, 'deepl', ?) "
                          "ON CONFLICT(month, engine) DO UPDATE SET chars = chars + excluded.chars", (month, chars))
        self.conn.commit()

    # -- API --------------------------------------------------------------------------------------
    def translate(self, texts: list[str], src: str, tgt: str, prefer_quality: bool = False) -> list[str | None]:
        """Traduce `texts` da `src` a `tgt`. Restituisce None per i testi che non è stato possibile tradurre."""
        src, tgt = (src or "").lower(), tgt.lower()
        if not texts:
            return []
        if not src or src == tgt:
            return list(texts)
        if src in PIVOT_VIA_EN and tgt != "en" and src != "en":
            # cinese, giapponese, coreano: NLLB traduce molto meglio verso l'inglese che verso l'italiano
            en = self.translate(texts, src, "en", prefer_quality)
            res = self.translate([e or "" for e in en], "en", tgt, prefer_quality)
            return [r if e else None for e, r in zip(en, res)]
        uniq = list(dict.fromkeys(t for t in texts if t))
        done = self._get(src, tgt, uniq)
        self.stats["cached"] += len(done)
        todo = [t for t in uniq if t not in done]
        if todo and self.out_of_time():
            self.stats["skipped_time"] += len(todo)  # ritenterà al prossimo giro
            todo = []
        if todo:
            # i sommari vanno spezzati in frasi: i modelli sono addestrati su frasi singole; dentro ogni frase i
            # virgolettati si traducono a parte (si ricompongono tra «»)
            segs = {t: [quote_segments(p) for p in split_sentences(t)] for t in todo}
            pieces = {t: [x for sg in sgs for _, x in sg] for t, sgs in segs.items()}
            flat = list(dict.fromkeys(p for ps in pieces.values() for p in ps))
            translated: dict[str, str] | None = None
            chars = sum(len(p) for p in flat)
            if prefer_quality and self._deepl_room(chars):
                try:
                    res = self.deepl.translate(flat, src, tgt)
                    translated, engine = dict(zip(flat, res)), "deepl"
                    self._count_deepl(chars)
                except TranslationUnavailable as exc:
                    log.warning("DeepL non disponibile (%s): uso il motore locale", exc)
            if translated is None and self.nllb is not None and self.nllb.supports(src, tgt):
                try:
                    res = self.nllb.translate(flat, src, tgt)
                    translated, engine = dict(zip(flat, res)), "nllb"
                except TranslationUnavailable as exc:
                    self.unavailable.setdefault("nllb", str(exc))
                    log.warning("%s: uso Argos", exc)
                    # ora valgono anche le traduzioni Argos già in cache
                    again = self._get(src, tgt, todo)
                    done.update(again)
                    todo = [t for t in todo if t not in again]
                    pieces = {t: pieces[t] for t in todo}
                    flat = list(dict.fromkeys(p for ps in pieces.values() for p in ps))
                    if not todo:
                        return [done.get(t) if t else t for t in texts]
            if translated is None:
                try:
                    res = self.argos.translate(flat, src, tgt)
                    translated, engine = dict(zip(flat, res)), "argos"
                except TranslationUnavailable as exc:
                    self.unavailable[f"{src}→{tgt}"] = str(exc)
                    self.stats["failed"] += len(todo)
                    log.warning("Traduzione %s→%s non disponibile: %s", src, tgt, exc)
            if translated is not None:
                if engine == "deepl":  # DeepL gestisce da sé le citazioni
                    new = [(t, " ".join(translated[p] for p in pieces[t])) for t in todo]
                else:
                    new = [(t, " ".join(join_segments(sg, translated) for sg in segs[t])) for t in todo]
                self._put(src, tgt, new, engine)
                done.update(new)
                self.stats[engine] += len(todo)
        return [done.get(t) if t else t for t in texts]


def translated_link(url: str, src: str, tgt: str) -> str:
    """Link che apre l'articolo tradotto da Google Traduttore (pagina originale, tradotta al volo).
    Nulla viene copiato o ripubblicato: la traduzione avviene quando clicchi."""
    from urllib.parse import quote

    sl = src if src and src not in ("", "unknown") else "auto"
    return f"https://translate.google.com/translate?sl={sl}&tl={tgt}&hl={tgt}&u={quote(url, safe='')}"
