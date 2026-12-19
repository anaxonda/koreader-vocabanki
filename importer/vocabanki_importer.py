#!/usr/bin/env python3
"""vocabanki importer: turns the lookups exported by the vocabanki KOReader
plugin into Anki notes, through AnkiConnect, with a language model writing
the explanations.

Settings come from command-line options or a TOML config file (--config);
see config.example.toml. API keys come from the environment or an env file.
"""

from __future__ import annotations

import argparse
import csv
import email.utils
import hashlib
import html
import json
import os
import re
import sqlite3
import shutil
import subprocess
import sys
import threading
import tomllib
import time
from concurrent.futures import ThreadPoolExecutor
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, UTC
from pathlib import Path


DEFAULT_CONFIG = Path.home() / ".config/vocabanki/config.toml"
DEFAULT_INPUT = Path.home() / "vocabanki/vocabulary_anki.tsv"
DEFAULT_STATE = Path.home() / ".local/state/vocabanki/state.sqlite3"
DEFAULT_ANKI_URL = "http://127.0.0.1:8765"
DEFAULT_ENV_FILE = Path.home() / ".config/vocabanki/env"
# Guards the state database while enrichment runs in worker threads.
DB_LOCK = threading.RLock()
DEFAULT_LLM_MODEL = "gpt-6-luna"
DEFAULT_NATIVE_LANGUAGE = "English"
DEFAULT_DECK = "KOReader Vocab"
DEFAULT_MODEL = "KOReader Vocab"
CHECKSUM_VERSION = "v10-front-hint"
ENRICHMENT_VERSION = "v9-paragraph-translation"
DEFAULT_LLM_MIN_INTERVAL = 0.2
DEFAULT_LLM_MAX_RETRIES = 4
RATE_LIMIT_BASE_DELAY = 15.0
RATE_LIMIT_MAX_DELAY = 300.0
ROW_RETRY_BASE_DELAY = 60.0
ROW_RETRY_MAX_DELAY = 6 * 3600.0
DEFAULT_STALE_DAYS = 7.0
HEARTBEAT_NAME = "vocabanki_heartbeat.txt"
EDITED_TAG = "edited"
MERGED_TAG = "koreader_vocab::merged"
SKIPPED_TAG = "koreader_vocab::skipped_language"
REMOVED_TAG = "koreader_vocab::removed_in_koreader"
# Removals are only applied when the TSV still holds at least this share of
# the imported rows, so a truncated or half-synced file cannot suspend the deck.
MIN_PRESENT_SHARE_FOR_REMOVALS = 0.5
ENRICHMENT_FIELDS = [
    "source_language",
    "gloss",
    "definition",
    "context_translation",
    "literal_translation",
    "collocation",
    "idiom",
    "frequency_usefulness",
    "word_family",
    "word_family_meanings",
    "register_tone",
    "etymology",
    "text_correction",
]
MODEL_FIELDS = ENRICHMENT_FIELDS + [
    "dictionary_lemma", "dictionary_pos", "reference_sentence", "paragraph_translation"
]
FIELDS = [
    "OccurrenceId",
    "SourceLanguage",
    "Word",
    "Highlight",
    "Context",
    "ContextHtml",
    "Definition",
    "ContextTranslation",
    "LiteralTranslation",
    "Collocation",
    "Idiom",
    "FrequencyUsefulness",
    "WordFamily",
    "WordFamilyMeanings",
    "RegisterTone",
    "Etymology",
    "EtymologyNote",
    "TextCorrection",
    "BookTitle",
    "ContextMode",
    "CreatedAt",
    "EnrichmentModel",
    "Lemma",
    "PartOfSpeech",
    "Gloss",
    "ContextBlank",
    "LookupInfo",
    "Production",
    "PublishedTranslation",
    "PublishedSource",
    "MachineTranslation",
    "Source",
    "FrontHint",
]

CARD_CSS = """
.card { font-family: sans-serif; font-size: 22px; text-align: left; line-height: 1.45;
  max-width: 46em; margin: 0 auto; padding: 0 .6em; }
.context { line-height: 1.5; margin-bottom: 1em; }
.headword { font-size: 24px; margin-bottom: .6em; }
.headword .pos { color: #666; font-size: 16px; }
.hint { color: #555; font-size: 18px; font-style: italic; }
.definition { font-size: 20px; line-height: 1.45; }
/* Translations are always in italics; the book's own words never are. */
.translation { font-size: 18px; line-height: 1.4; margin-top: .8em; font-style: italic; color: #333; }
.translation .label { font-style: normal; }
.nightMode .translation { color: #ddd; }
.language-note { font-size: 17px; line-height: 1.4; margin-top: .8em; }
.bitext { margin-top: 1.2em; border-top: 1px solid #ccc; padding-top: .6em; }
.source { color: #777; font-size: 14px; margin-bottom: .7em; }
.source .title { font-style: italic; color: #444; }
.source .sep { color: #bbb; margin: 0 .35em; }
.source .mt { margin-left: .6em; padding: 0 .45em; border: 1px solid #ccc; border-radius: 3px; font-size: 12px; }
.nightMode .source .title { color: #ccc; }
.bitext-columns { display: flex; flex-wrap: wrap; gap: 1.5em; font-size: 17px; line-height: 1.55; }
.bitext-columns > div { flex: 1 1 16em; }
/* The book's own text: upright serif, like the page it came from. */
.bitext-source { font-family: Georgia, "Noto Serif", "DejaVu Serif", serif; color: #222; }
/* The translation: a quieter voice, set off by a rule on its left. */
.bitext-target { color: #555; border-left: 3px solid #d8d2c4; padding-left: .8em; font-style: italic; }
.nightMode .bitext-source { color: #e6e6e6; }
.nightMode .bitext-target { color: #b0b0b0; border-left-color: #555; }
.bitext mark { background: #fff1a8; color: inherit; padding: 0 .1em; }
.bitext-target mark { background: #f3ead0; }
.nightMode .bitext mark { background: #6b5d1a; }
.nightMode .bitext-target mark { background: #4a4330; }
.front-hint { color: #999; font-size: 14px; margin-top: -.4em; }
.front-hint i { color: #777; }
.lookups { color: #8a5a00; font-size: 14px; margin: 0 0 .6em; }
.labels { margin: -.3em 0 .5em; }
.pill { display: inline-block; font-size: 12px; color: #666; border: 1px solid #d5d5d5;
  border-radius: 9px; padding: 0 .55em; margin-right: .35em; }
.nightMode .pill { color: #aaa; border-color: #555; }
.correction { border-left: 3px solid #b78324; padding-left: .7em; }
.meta { color: #666; font-size: 14px; margin-top: 1em; line-height: 1.5; }
.label { color: #666; font-size: 13px; text-transform: uppercase; }
.unverified { text-transform: none; font-style: italic; }
/* Night mode: the small grey text needs more contrast on a dark background. */
.nightMode .label, .nightMode .meta, .nightMode .headword .pos, .nightMode .hint { color: #aaa; }
.nightMode .source, .nightMode .front-hint { color: #999; }
.nightMode .front-hint i { color: #bbb; }
.nightMode .lookups { color: #e0a84a; }
"""

HEADWORD_HTML = (
    '<div class="headword"><b>{{#Lemma}}{{Lemma}}{{/Lemma}}{{^Lemma}}{{Word}}{{/Lemma}}</b>'
    '{{#PartOfSpeech}} <span class="pos">{{PartOfSpeech}}</span>{{/PartOfSpeech}}'
    "{{#Gloss}} — {{Gloss}}{{/Gloss}}</div>"
)
LOOKUP_INFO_HTML = '{{#LookupInfo}}<div class="lookups">{{LookupInfo}}</div>{{/LookupInfo}}'
LABELS_HTML = (
    '<div class="labels">{{#FrequencyUsefulness}}<span class="pill">{{FrequencyUsefulness}}</span>{{/FrequencyUsefulness}}'
    '{{#RegisterTone}}<span class="pill">{{RegisterTone}}</span>{{/RegisterTone}}</div>'
)
# Book title and chapter under the sentence on the front: recalls the scene
# without giving away the meaning. Hidden by CSS with --no-front-hint.
FRONT_HINT_HTML = '{{#FrontHint}}<div class="front-hint">{{FrontHint}}</div>{{/FrontHint}}'
NO_FRONT_HINT_CSS = ".front-hint { display: none; }\n"
RECOGNITION_BACK = (
    "{{FrontSide}}<hr>\n"
    + HEADWORD_HTML
    + LABELS_HTML
    + LOOKUP_INFO_HTML
    + """
<div class="definition"><div class="label">Meaning in context</div>{{Definition}}</div>
<div class="translation"><div class="label">Natural translation</div>{{ContextTranslation}}</div>
<div class="translation"><div class="label">Literal translation</div>{{LiteralTranslation}}</div>
{{#TextCorrection}}<div class="language-note correction"><div class="label">Probable text correction</div>{{TextCorrection}}</div>{{/TextCorrection}}
{{#Etymology}}<div class="language-note"><div class="label">Etymology{{#EtymologyNote}} <span class="unverified">· {{EtymologyNote}}</span>{{/EtymologyNote}}</div>{{Etymology}}</div>{{/Etymology}}
<div class="meta">
{{#Collocation}}<div><b>Collocation:</b> {{Collocation}}</div>{{/Collocation}}
{{#Idiom}}<div><b>Idiom:</b> {{Idiom}}</div>{{/Idiom}}
{{#WordFamilyMeanings}}<div><b>Family:</b> {{WordFamilyMeanings}}</div>{{/WordFamilyMeanings}}
{{^WordFamilyMeanings}}{{#WordFamily}}<div><b>Family:</b> {{WordFamily}}</div>{{/WordFamily}}{{/WordFamilyMeanings}}
</div>
<div class="bitext">
<div class="source">{{Source}}{{#MachineTranslation}}<span class="mt">machine translation</span>{{/MachineTranslation}}</div>
{{#PublishedTranslation}}<div class="bitext-columns">
<div class="bitext-source">{{PublishedSource}}</div>
<div class="bitext-target">{{PublishedTranslation}}</div>
</div>{{/PublishedTranslation}}
</div>"""
)
CARD_TEMPLATE_MAP = {
    "Recognition": {
        "Front": '<div class="context">{{ContextHtml}}</div>' + FRONT_HINT_HTML,
        "Back": RECOGNITION_BACK,
    },
}
# Only generated for notes whose Production field is non-empty, and only
# added to the note type with --production-cards (adding a card type makes
# Anki ask for a one-way full sync once).
PRODUCTION_TEMPLATE = {
    "Name": "Fill in the word",
    "Front": (
        '{{#Production}}<div class="context">{{ContextBlank}}</div>'
        '<div class="hint">{{Gloss}}</div>' + FRONT_HINT_HTML + '{{/Production}}'
    ),
    "Back": (
        "{{FrontSide}}<hr>\n"
        + HEADWORD_HTML
        + '\n<div class="context">{{ContextHtml}}</div>'
        '\n<div class="translation">{{ContextTranslation}}</div>'
    ),
}
CARD_TEMPLATES = [
    {"Name": name, "Front": template["Front"], "Back": template["Back"]}
    for name, template in CARD_TEMPLATE_MAP.items()
]


def log(message: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


class AnkiUnavailable(RuntimeError):
    """AnkiConnect could not be reached; the whole pass is retried later."""


class AnkiConnect:
    def __init__(self, url: str) -> None:
        self.url = url

    def call(self, action: str, **params):
        payload = json.dumps({"action": action, "version": 6, "params": params}).encode()
        request = urllib.request.Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                result = json.loads(response.read().decode())
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            raise AnkiUnavailable(str(getattr(exc, "reason", exc))) from exc
        if result.get("error"):
            if "close the affected editor" in str(result["error"]).casefold():
                raise AnkiEditorBusy(f"{action}: {result['error']}")
            raise RuntimeError(f"{action}: {result['error']}")
        return result.get("result")


class AnkiEditorBusy(RuntimeError):
    """Anki refused a write because the note (or its note type) is open in an
    editor. Not the row's fault: retry on the next pass."""


class LLMRateLimitError(RuntimeError):
    """Raised after language-model rate-limit retries have been exhausted."""


class LLMQuotaExhausted(LLMRateLimitError):
    """The API account has no credit left. Retrying does not help; the queue
    pauses until credit is added."""


LLM_QUOTA_PAUSE = 3600.0


class DictionaryUnavailable(RuntimeError):
    """A dictionary site kept failing; the row should be retried later."""


class DictionaryEvidence:
    SPANISH_API = "https://rae-api.com/api/words/"
    FRENCH_API = "https://www.portail-lexical.fr/api/"

    SOURCES = ("rae", "portail-lexical", "wiktionary")

    def __init__(self, conn: sqlite3.Connection, sources=SOURCES) -> None:
        self.conn = conn
        self.sources = list(sources)

    RETRY_DELAYS = (2.0, 5.0, 15.0, 30.0, 60.0)
    # Requests to one site are spaced out, also across worker threads: these
    # are free community services that rate-limit.
    MIN_INTERVAL = 1.0
    HOST_INTERVALS = {"kaikki.org": 0.3}
    # A site that answers 429 with a long Retry-After (a daily quota) is
    # skipped until then instead of being retried.
    LONG_RETRY_AFTER = 120.0
    _pace_lock = threading.Lock()
    _next_at: dict[str, float] = {}
    _blocked_until: dict[str, float] = {}

    @classmethod
    def _pace(cls, url: str) -> None:
        host = urllib.parse.urlsplit(url).netloc
        with cls._pace_lock:
            if cls._blocked_until.get(host, 0.0) > time.time():
                raise DictionaryUnavailable(f"{host}: over its request quota for now")
            start = max(time.monotonic(), cls._next_at.get(host, 0.0))
            cls._next_at[host] = start + cls.HOST_INTERVALS.get(host, cls.MIN_INTERVAL)
        delay = start - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    @classmethod
    def _get_json(cls, url: str):
        """GET a JSON document, waiting and retrying when the dictionary site
        rate-limits (429) or is briefly unavailable (503). A word the site
        does not have (404) gives None; a site that stays unavailable raises
        DictionaryUnavailable, so the row is retried later instead of losing
        its etymology."""
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "vocabanki-importer/0.1"},
        )
        for delay in cls.RETRY_DELAYS + (None,):
            cls._pace(url)
            try:
                with urllib.request.urlopen(request, timeout=15) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code not in (429, 500, 502, 503, 504):
                    raise
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if exc.code == 429 and retry_after and retry_after.isdigit() \
                        and float(retry_after) > cls.LONG_RETRY_AFTER:
                    host = urllib.parse.urlsplit(url).netloc
                    cls._blocked_until[host] = time.time() + float(retry_after)
                    log(f"{host} is over its request quota; not using it for {int(retry_after) // 60} minutes")
                    raise DictionaryUnavailable(f"{host}: HTTP 429, quota") from exc
                if delay is None:
                    raise DictionaryUnavailable(f"{urllib.parse.urlsplit(url).netloc}: HTTP {exc.code}") from exc
                time.sleep(delay)
            except (urllib.error.URLError, TimeoutError) as exc:
                if delay is None:
                    raise DictionaryUnavailable(f"{urllib.parse.urlsplit(url).netloc}: {exc}") from exc
                time.sleep(delay)

    def _cached(self, cache_key: str, loader) -> str:
        with DB_LOCK:
            row = self.conn.execute(
                "SELECT evidence FROM dictionary_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        if row:
            return row[0]
        evidence = loader()
        if evidence:
            with DB_LOCK:
                self.conn.execute(
                    "INSERT OR REPLACE INTO dictionary_cache (cache_key, evidence, fetched_at) VALUES (?, ?, ?)",
                    (cache_key, evidence, int(time.time())),
                )
                self.conn.commit()
        return evidence

    @staticmethod
    def _spanish_evidence(payload: dict) -> tuple[str, list[str]]:
        meanings = payload.get("data", {}).get("meanings") or []
        lines = []
        parents = []
        for index, meaning in enumerate(meanings, 1):
            origin = (meaning.get("origin") or {}).get("raw", "").strip()
            if origin:
                lines.append(f"homonym {index} origin: {origin}")
                match = re.fullmatch(r"De ([\wáéíóúüñÁÉÍÓÚÜÑ-]+)\.", origin)
                if match:
                    parents.append(match.group(1))
            senses = [
                sense.get("description", "").strip()
                for sense in meaning.get("senses") or []
                if sense.get("description")
            ]
            if senses:
                lines.append(f"homonym {index} senses: {'; '.join(senses[:3])}")
            for locution in (meaning.get("locutions") or [])[:3]:
                descriptions = [
                    sense.get("description", "").strip()
                    for sense in locution.get("senses") or []
                    if sense.get("description")
                ]
                if descriptions:
                    lines.append(
                        f"expression {locution.get('expression', '')}: "
                        f"{' ; '.join(descriptions[:2])}"
                    )
        return "\n".join(lines), parents

    def _spanish(self, lemma: str) -> str:
        quoted = urllib.parse.quote(lemma, safe="")
        payload = self._get_json(self.SPANISH_API + quoted) or {}
        evidence, parents = self._spanish_evidence(payload)
        for parent in dict.fromkeys(parents):
            try:
                parent_payload = self._get_json(
                    self.SPANISH_API + urllib.parse.quote(parent, safe="")
                ) or {}
            except (urllib.error.URLError, DictionaryUnavailable, json.JSONDecodeError):
                continue
            parent_evidence, _ = self._spanish_evidence(parent_payload)
            if parent_evidence:
                evidence += f"\nparent entry {parent}:\n{parent_evidence}"
        return evidence

    @staticmethod
    def _plain_html(fragment: str) -> str:
        text = re.sub(r"<[^>]+>", " ", fragment)
        return " ".join(html.unescape(text).split())

    def _french(self, lemma: str, part_of_speech: str) -> str:
        query = urllib.parse.quote(lemma, safe="")
        matches = self._get_json(self.FRENCH_API + "search/" + query) or []
        pos_map = {
            "noun": "nom",
            "verb": "verbe",
            "adjective": "adjectif",
            "adverb": "adverbe",
        }
        wanted_pos = pos_map.get(part_of_speech.lower(), part_of_speech.lower())
        match = next(
            (item for item in matches if item.get("pos", "").lower() == wanted_pos),
            matches[0] if matches else None,
        )
        if not match:
            return ""
        form = urllib.parse.quote(match["form"], safe="")
        pos = urllib.parse.quote(match["pos"], safe="")
        payload = self._get_json(self.FRENCH_API + f"word/{form}/{pos}") or {}
        for item in payload.get("content") or []:
            if item.get("id") == "etymology":
                fragments = item.get("content") or []
                return self._plain_html(" ".join(fragments))
        return ""

    KAIKKI = "https://kaikki.org/"
    # Wiktionaries in other languages that kaikki.org extracts, with the name
    # each uses for its own language. English Wiktionary covers every language.
    NATIVE_WIKTIONARIES = {
        "spanish": ("eswiktionary", "Español"),
        "french": ("frwiktionary", "Français"),
        "german": ("dewiktionary", "Deutsch"),
        "portuguese": ("ptwiktionary", "Português"),
        "russian": ("ruwiktionary", "Русский"),
        "dutch": ("nlwiktionary", "Nederlands"),
        "japanese": ("jawiktionary", "日本語"),
        "korean": ("kowiktionary", "한국어"),
        "turkish": ("trwiktionary", "Türkçe"),
    }

    @staticmethod
    def _strip_etymology_tree(text: str, language: str, lemma: str) -> str:
        """kaikki.org puts English Wiktionary's "Etymology tree" (one ancestor
        per line, ending with the word itself) before the prose: keep the prose."""
        if not text.startswith("Etymology tree"):
            return text.strip()
        lines = text.splitlines()
        own = f"{language} {lemma}".casefold()
        for index in range(len(lines) - 1, -1, -1):
            if lines[index].strip().casefold() == own:
                return "\n".join(lines[index + 1:]).strip()
        prose = [line for line in lines if len(line.split()) >= 6]
        return "\n".join(prose).strip()

    def _kaikki(self, edition: str, language: str, lemma: str) -> list[str]:
        q = urllib.parse.quote
        url = f"{self.KAIKKI}{edition}/{q(language)}/meaning/{q(lemma[0])}/{q(lemma[:2])}/{q(lemma)}.jsonl"
        request = urllib.request.Request(url, headers={"User-Agent": "vocabanki-importer/0.1"})
        for delay in self.RETRY_DELAYS[:2] + (None,):
            self._pace(url)
            try:
                with urllib.request.urlopen(request, timeout=15) as response:
                    body = response.read().decode("utf-8")
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return []
                if exc.code not in (429, 500, 502, 503, 504) or delay is None:
                    raise DictionaryUnavailable(f"kaikki.org: HTTP {exc.code}") from exc
                time.sleep(delay)
            except (urllib.error.URLError, TimeoutError) as exc:
                if delay is None:
                    raise DictionaryUnavailable(f"kaikki.org: {exc}") from exc
                time.sleep(delay)
        texts: list[str] = []
        for line in body.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            found = entry.get("etymology_texts") or [entry.get("etymology_text") or ""]
            for text in found:
                text = self._strip_etymology_tree(text, language, lemma)
                if text and text not in texts:
                    texts.append(text)
        return texts[:3]

    def _wiktionary(self, language: str, lemma: str) -> str:
        """Etymologies from English Wiktionary and, where kaikki.org has it,
        the Wiktionary in the word's own language."""
        parts = []
        english = self._kaikki("dictionary", language.title(), lemma)
        if english:
            parts.append("English Wiktionary:\n" + "\n".join(english))
        native = self.NATIVE_WIKTIONARIES.get(language)
        if native:
            texts = self._kaikki(native[0], native[1], lemma)
            if texts:
                parts.append(f"{native[1]} Wiktionary:\n" + "\n".join(texts))
        return "\n\n".join(parts)[:3000]

    def lookup(self, language: str, lemma: str, part_of_speech: str) -> str:
        """Dictionary evidence for a lemma: the language's own dictionary site
        first, then Wiktionary. A site that is unavailable (or over its quota)
        is skipped; only when every source is unavailable does this raise
        DictionaryUnavailable, so the row is retried later."""
        language = language.strip().lower()
        lemma = lemma.strip()
        if not lemma or language in ("", "uncertain"):
            return ""
        sources = []
        for name in self.sources:  # in the configured order
            if name == "rae" and language == "spanish":
                sources.append((f"spanish:{lemma.casefold()}", lambda: self._spanish(lemma)))
            elif name == "portail-lexical" and language == "french":
                sources.append((f"french:{lemma.casefold()}:{part_of_speech.casefold()}",
                                lambda: self._french(lemma, part_of_speech)))
            elif name == "wiktionary":
                sources.append((f"wiktionary:{language}:{lemma}", lambda: self._wiktionary(language, lemma)))
        if not sources:
            return ""
        unavailable = []
        for key, loader in sources:
            try:
                evidence = self._cached(key, loader)
            except DictionaryUnavailable as exc:
                unavailable.append(str(exc))
                continue
            if evidence:
                return evidence
        if len(unavailable) == len(sources):
            raise DictionaryUnavailable("; ".join(unavailable))
        return ""


def _openai_error(exc: urllib.error.HTTPError) -> dict:
    """The "error" object of an OpenAI error response, or {}."""
    try:
        body = json.loads(exc.read().decode("utf-8", "replace"))
    except (AttributeError, ValueError, OSError):
        return {}
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


class OpenAIClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        dictionary: DictionaryEvidence | None,
        min_interval: float = DEFAULT_LLM_MIN_INTERVAL,
        max_retries: int = DEFAULT_LLM_MAX_RETRIES,
        provider: str = "openai",
        native_language: str = DEFAULT_NATIVE_LANGUAGE,
        base_url: str = "",
        model_etymology: bool = False,
    ) -> None:
        self.model_etymology = model_etymology
        self.api_key = api_key
        self.provider = provider
        self.native_language = native_language
        self.base_url = base_url.rstrip("/")
        if provider == "openrouter" and "/" not in model:
            model = f"openai/{model}"
        self.model = model
        self.dictionary = dictionary
        self.min_interval = max(0.0, min_interval)
        self.max_retries = max(0, max_retries)
        self.next_request_at = 0.0
        self.spent = 0.0  # USD, when the provider reports cost (OpenRouter)
        self.pace_lock = threading.Lock()

    @property
    def cache_model(self) -> str:
        """Identifies what produced an enrichment, for the cache: the model,
        and the card language when it is not the default."""
        if self.native_language == DEFAULT_NATIVE_LANGUAGE:
            return self.model
        return f"{self.model}|{self.native_language}"

    def _pace_request(self) -> None:
        with self.pace_lock:  # shared by the worker threads
            start = max(time.monotonic(), self.next_request_at)
            self.next_request_at = start + self.min_interval
        delay = start - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    @staticmethod
    def _retry_after_seconds(exc: urllib.error.HTTPError) -> float | None:
        milliseconds = exc.headers.get("retry-after-ms") if exc.headers else None
        if milliseconds:
            try:
                return max(0.0, float(milliseconds) / 1000.0)
            except ValueError:
                pass
        value = exc.headers.get("Retry-After") if exc.headers else None
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                try:
                    retry_at = email.utils.parsedate_to_datetime(value)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=UTC)
                    return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    pass
        return None

    def _rate_limit_delay(self, exc: urllib.error.HTTPError, retry_number: int) -> float:
        exponential = RATE_LIMIT_BASE_DELAY * (2 ** (retry_number - 1))
        server_delay = self._retry_after_seconds(exc) or 0.0
        return max(min(RATE_LIMIT_MAX_DELAY, exponential), server_delay)

    def _request_json(
        self, prompt: str, fields: list[str], occurrence_id: str, purpose: str
    ) -> dict:
        response_schema = {
            "type": "object",
            "properties": {field: {"type": "string"} for field in fields},
            "required": fields,
            "additionalProperties": False,
        }
        if self.provider == "compatible":
            url = f"{self.base_url}/chat/completions"
            request_body = {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 3000,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "vocabulary_enrichment",
                        "strict": True,
                        "schema": response_schema,
                    },
                },
            }
        elif self.provider == "openrouter":
            url = "https://openrouter.ai/api/v1/chat/completions"
            request_body = {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "reasoning": {"effort": "medium"},
                "max_tokens": 3000,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "vocabulary_enrichment",
                        "strict": True,
                        "schema": response_schema,
                    },
                },
                # Only route to hosts that honour the JSON schema.
                "provider": {"require_parameters": True},
                "usage": {"include": True},
            }
        else:
            url = "https://api.openai.com/v1/responses"
            request_body = {
                "model": self.model,
                "input": prompt,
                "reasoning": {"effort": "medium"},
                "max_output_tokens": 3000,
                "store": False,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "vocabulary_enrichment",
                        "strict": True,
                        "schema": response_schema,
                    },
                    "verbosity": "low",
                },
            }
        payload = json.dumps(request_body).encode()
        for attempt in range(self.max_retries + 1):
            self._pace_request()
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            request = urllib.request.Request(url, data=payload, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    result = json.loads(response.read().decode())
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 402:  # OpenRouter: out of credit or key limit reached
                    message = _openai_error(exc).get("message", "insufficient credit")
                    raise LLMQuotaExhausted(f"{self.provider}: {message}") from exc
                if exc.code != 429:
                    raise
                error = _openai_error(exc)
                if error.get("type") == "insufficient_quota":
                    raise LLMQuotaExhausted(
                        f"OpenAI account has no credit left ({error.get('code', 'insufficient_quota')}); "
                        "add credit at platform.openai.com/settings/organization/billing"
                    ) from exc
                retry_number = attempt + 1
                delay = self._rate_limit_delay(exc, retry_number)
                if attempt >= self.max_retries:
                    raise LLMRateLimitError(
                        f"{self.provider} rate limit persisted after {self.max_retries} retries"
                    ) from exc
                log(
                    f"{self.provider} rate limited; waiting {delay:.0f}s "
                    f"before retry {retry_number}/{self.max_retries}"
                )
                time.sleep(delay)
        usage = result.get("usage") or {}
        if usage:
            cost = ""
            if isinstance(usage.get("cost"), (int, float)):
                with self.pace_lock:
                    self.spent += usage["cost"]
                cost = f", ${usage['cost']:.5f} (session ${self.spent:.4f})"
            log(
                f"{self.provider} {purpose} usage for {occurrence_id}: "
                f"{usage.get('input_tokens', usage.get('prompt_tokens', 0))} input, "
                f"{usage.get('output_tokens', usage.get('completion_tokens', 0))} output{cost}"
            )
        for choice in result.get("choices", []):
            content = (choice.get("message") or {}).get("content")
            if content:
                return json.loads(strip_json_fence(content))
        for item in result.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    return json.loads(strip_json_fence(content["text"]))
        raise RuntimeError(f"{self.provider} response did not contain structured output text")

    def _etymology(self, row: dict[str, str], enrichment: dict[str, str], evidence: str,
                   occurrence_id: str, lemma: str) -> str:
        conn = getattr(self.dictionary, "conn", None)
        key = _etymology_cache_key(self.cache_model, enrichment, evidence, lemma)
        if conn is not None:
            with DB_LOCK:
                conn.execute("CREATE TABLE IF NOT EXISTS etymology_cache (cache_key TEXT PRIMARY KEY, etymology TEXT)")
                hit = conn.execute("SELECT etymology FROM etymology_cache WHERE cache_key = ?", (key,)).fetchone()
            if hit:
                return hit[0]
        answer = self._request_json(
            etymology_prompt(row, enrichment, evidence, self.native_language),
            ["etymology"], occurrence_id, "etymology",
        )
        etymology = strip_source_links(str(answer.get("etymology", "")).strip())
        if conn is not None and etymology:
            with DB_LOCK:
                conn.execute("INSERT OR REPLACE INTO etymology_cache VALUES (?, ?)", (key, etymology))
                conn.commit()
        return etymology

    def enrich(self, row: dict[str, str]) -> dict[str, str]:
        occurrence_id = row.get("occurrence_id", "test")
        raw = self._request_json(
            enrichment_prompt(row, self.native_language), MODEL_FIELDS, occurrence_id, "card"
        )
        enrichment = normalize_enrichment(raw)
        lemma = str(raw.get("dictionary_lemma", ""))
        evidence = ""
        if self.dictionary is not None:
            try:
                evidence = self.dictionary.lookup(
                    enrichment["source_language"], lemma, str(raw.get("dictionary_pos", ""))
                )
            except (urllib.error.URLError, json.JSONDecodeError) as exc:
                log(f"dictionary lookup failed for {occurrence_id}: {exc}")
        if evidence:
            enrichment["etymology"] = self._etymology(row, enrichment, evidence, occurrence_id, lemma)
            return enforce_evidence_policy(enrichment, True)
        if self.model_etymology and enrichment.get("source_language", "uncertain") != "uncertain":
            # No dictionary entry: the model writes it from what it knows,
            # and the card marks it unverified.
            enrichment["etymology"] = self._etymology(row, enrichment, "", occurrence_id, lemma)
            enrichment["etymology_unverified"] = "1" if enrichment["etymology"] else ""
            return enforce_evidence_policy(enrichment, True)
        return enforce_evidence_policy(enrichment, False)


def _etymology_cache_key(model: str, enrichment: dict[str, str], evidence: str, lemma: str) -> str:
    """The etymology depends on the word and the dictionary evidence, not on
    the sentence, so every lookup of a lemma can share one."""
    digest = hashlib.sha256(evidence.encode("utf-8")).hexdigest()[:16]
    return "\x1f".join([ENRICHMENT_VERSION, model, enrichment.get("source_language", "").casefold(),
                         lemma.casefold(), digest])


# openai: OpenAI's Responses API. openrouter: OpenRouter (any of its models).
# compatible: any OpenAI-compatible chat completions endpoint (--llm-base-url),
# e.g. a local Ollama or LM Studio server; its key is optional.
API_KEY_NAMES = {
    "openai": ("OPENAI_API_KEY", "OPENAI_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "compatible": ("LLM_API_KEY",),
}


def load_api_key(env_path: Path, provider: str = "openai") -> str | None:
    names = API_KEY_NAMES[provider]
    for name in names:
        if os.environ.get(name):
            return os.environ[name]
    if not env_path.exists():
        return None
    with env_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() in names:
                return value.strip().strip("\"'")
    return None


def _plain_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return " ".join(html.unescape(text).split())


def _match_key(text: str) -> str:
    """Normalized text for matching a lookup's context against book paragraphs."""
    text = unicodedata.normalize("NFC", text.replace("<br>", " ").replace("↔", " "))
    text = re.sub(r"[\"“”«»‘’'`]", "", text)
    return " ".join(text.casefold().split())


def _title_key(title: str) -> str:
    title = unicodedata.normalize("NFKD", title)
    return "".join(ch for ch in title.casefold() if ch.isalnum())


class BitextIndex:
    """Published translations from bilingual EPUBs, as made by the bitextual
    tool: every source paragraph ends with a noteref link (class
    "bitextual-note-ref", shown as "↔") to an <aside> holding its English
    translation. Lookups are matched to paragraphs by their context text, so
    backfilled rows without a position work too."""

    MAX_REFERENCE_CHARS = 3000
    # "bitextual-note-ref" in current bitextual versions, "note-ref" in the
    # first ones: accept both.
    NOTEREF = re.compile(r'<a\b[^>]*class="(?:[^"]*\s)?(?:bitextual-)?note-ref(?:\s[^"]*)?"[^>]*>.*?</a>', re.S)

    def __init__(self, dirs: list[Path]) -> None:
        self.dirs = [d for d in dirs if d]
        # (title key, [(source match key, source text, english, location)])
        self.books: list[tuple[str, list[tuple[str, str, str, dict]]]] = []
        self.signature: tuple = ()

    def _epubs(self) -> list[Path]:
        found = []
        for directory in self.dirs:
            if directory.is_file() and directory.suffix == ".epub":
                found.append(directory)
            elif directory.is_dir():
                found.extend(sorted(directory.rglob("*.epub")))
        return found

    def refresh(self) -> None:
        """(Re)load the books when the set of EPUB files or their mtimes changed."""
        epubs = self._epubs()
        signature = tuple((str(p), p.stat().st_mtime_ns) for p in epubs)
        if signature == self.signature:
            return
        self.signature = signature
        self.books = []
        for path in epubs:
            try:
                book = self._load(path)
            except (zipfile.BadZipFile, OSError, KeyError, UnicodeDecodeError) as exc:
                log(f"could not read {path}: {exc}")
                continue
            if book and book[1]:
                self.books.append(book)

    @staticmethod
    def _opf(epub: zipfile.ZipFile, names: list[str]) -> tuple[str, str, list[str], str]:
        """(title, author, linear spine documents in order, toc path) from the OPF."""
        opf_name = next((n for n in names if n.endswith(".opf")), None)
        if not opf_name:
            return "", "", [], ""
        opf = epub.read(opf_name).decode("utf-8", "replace")
        base = opf_name.rsplit("/", 1)[0] + "/" if "/" in opf_name else ""
        title = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S)
        authors = re.findall(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S)
        manifest = {}
        toc = ""
        for item in re.finditer(r"<item\b[^>]*>", opf):
            attrs = dict(re.findall(r'(\w[\w-]*)="([^"]*)"', item.group(0)))
            href = base + urllib.parse.unquote(attrs.get("href", ""))
            manifest[attrs.get("id", "")] = href
            if attrs.get("media-type") == "application/x-dtbncx+xml" or "nav" in attrs.get("properties", "").split():
                toc = toc or href
        spine = []
        for ref in re.finditer(r"<itemref\b[^>]*>", opf):
            attrs = dict(re.findall(r'(\w[\w-]*)="([^"]*)"', ref.group(0)))
            if attrs.get("linear") != "no" and attrs.get("idref") in manifest:
                spine.append(manifest[attrs["idref"]])
        def natural(name: str) -> str:  # "Ferrer Soto, Tomás" -> "Tomás Ferrer Soto"
            last, comma, first = name.partition(",")
            return f"{first.strip()} {last.strip()}" if comma and "," not in first else name

        author = ", ".join(natural(_plain_text(a)) for a in authors if _plain_text(a))
        return (_plain_text(title.group(1)) if title else ""), author, spine, toc

    @staticmethod
    def _toc_entries(epub: zipfile.ZipFile, toc: str) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
        """([(chapter title, document, anchor)], [(print page label, document,
        anchor)]), each in reading order. The page list, when the book has
        one, gives the page numbers of the printed edition."""
        if not toc:
            return [], []
        try:
            text = epub.read(toc).decode("utf-8", "replace")
        except KeyError:
            return [], []
        base = toc.rsplit("/", 1)[0] + "/" if "/" in toc else ""

        def section(pattern: str) -> str:
            match = re.search(pattern, text, re.S)
            return match.group(0) if match else ""

        if toc.endswith(".ncx"):
            point = r"<navLabel>\s*<text>(.*?)</text>.*?<content\b[^>]*src=\"([^\"]*)\""
            chapters = re.findall(point, section(r"<navMap\b.*?</navMap>"), re.S)
            pages = re.findall(point, section(r"<pageList\b.*?</pageList>"), re.S)
        else:
            link = r'<a\b[^>]*href="([^"]*)"[^>]*>(.*?)</a>'
            toc_nav = section(r'<nav\b[^>]*epub:type="toc".*?</nav>') or text
            page_nav = section(r'<nav\b[^>]*epub:type="page-list".*?</nav>')
            chapters = [(t, h) for h, t in re.findall(link, toc_nav, re.S)]
            pages = [(t, h) for h, t in re.findall(link, page_nav, re.S)]

        def entries(found):
            result = []
            for label, src in found:
                target, _, anchor = urllib.parse.unquote(src).partition("#")
                result.append((_plain_text(label), base + target, anchor))
            return result

        return entries(chapters), entries(pages)

    @classmethod
    def _load(cls, path: Path) -> tuple[str, list[tuple[str, str, str, dict]]] | None:
        with zipfile.ZipFile(path) as epub:
            names = epub.namelist()
            docs = {
                n: epub.read(n).decode("utf-8", "replace")
                for n in names
                if n.endswith((".xhtml", ".html", ".htm"))
            }
            if not any(cls.NOTEREF.search(d) for d in docs.values()):
                return None
            title, author, spine, toc = cls._opf(epub, names)
            toc_entries, page_entries = cls._toc_entries(epub, toc)
        asides: dict[tuple[str, str], str] = {}
        machine_notes: set[tuple[str, str]] = set()
        for name, doc in docs.items():
            for match in re.finditer(r'<aside\b([^>]*\bid="([^"]+)"[^>]*)>(.*?)</aside>', doc, re.S):
                text = re.sub(r"\s*(Back|↩)\s*$", "", _plain_text(match.group(3)))
                asides[(name, match.group(2))] = text
                # bitextual-epub --translate marks its notes as machine-made
                if "bitextual-machine-translation" in match.group(1):
                    machine_notes.add((name, match.group(2)))

        # Positions are counted in characters of plain text over the linear
        # spine, so "40% into the book" matches roughly what a reader shows.
        reading = [n for n in spine if n in docs] or sorted(docs)
        doc_start: dict[str, int] = {}
        total = 0
        for name in reading:
            doc_start[name] = total
            total += len(_plain_text(re.sub(r"<aside\b.*?</aside>", "", docs[name], flags=re.S)))
        total = max(total, 1)

        def position(name: str, anchor: str) -> int | None:
            if name not in doc_start:
                return None
            if not anchor:
                return doc_start[name]
            at = re.search(rf'\bid="{re.escape(anchor)}"', docs[name])
            return doc_start[name] + (len(_plain_text(docs[name][: at.start()])) if at else 0)

        chapters = sorted(
            (pos, label) for label, name, anchor in toc_entries
            if label and (pos := position(name, anchor)) is not None
        )
        # Front matter (cover, title page) is not a chapter: a chapter list
        # whose last entry starts in the first 5% of the book has no chapters.
        if not chapters or chapters[-1][0] < total * 0.05:
            chapters = []
        print_pages = sorted(
            (pos, label) for label, name, anchor in page_entries
            if label and (pos := position(name, anchor)) is not None
        )

        def locate(pos: int) -> dict:
            location = {"author": author, "book_percent": str(round(100 * pos / total))}
            current = [c for c in chapters if c[0] <= pos]
            if current:
                start, label = current[-1]
                later = [c[0] for c in chapters if c[0] > start]
                end = later[0] if later else total
                # One entry holding most of the book ("Début du texte") is
                # not a chapter worth naming.
                if end - start <= total * 0.5:
                    location["chapter"] = label
                    location["chapter_percent"] = str(round(100 * (pos - start) / max(end - start, 1)))
            page = [label for page_pos, label in print_pages if page_pos <= pos]
            if page:
                location["page"] = page[-1]
            return location

        pairs = []
        for name, doc in docs.items():
            base = name.rsplit("/", 1)[0] + "/" if "/" in name else ""
            body = re.search(r"<body\b[^>]*>", doc)
            start = body.end() if body else 0
            offset = len(_plain_text(doc[:start])) if name in doc_start else 0
            # A paragraph's source text runs from the previous link (or the
            # start of the body) to its own link. This works whether the
            # book uses <p> elements or <span>s separated by <br/>.
            for ref in cls.NOTEREF.finditer(doc, start):
                segment = doc[start:ref.start()]
                start = ref.end()
                source_text = _plain_text(segment).replace("↔", "").strip()
                paragraph_pos = doc_start.get(name, 0) + offset
                offset += len(_plain_text(segment)) + 1
                href = re.search(r'href="([^"]*)"', ref.group(0))
                if not href or "#" not in href.group(1):
                    continue
                target_file, target_id = href.group(1).split("#", 1)
                target = base + urllib.parse.unquote(target_file) if target_file else name
                english = asides.get((target, target_id))
                source = _match_key(source_text)
                if english and source:
                    location = locate(paragraph_pos) if name in doc_start else {"author": author}
                    if (target, target_id) in machine_notes:
                        location["reference_kind"] = "machine"
                    pairs.append((source, source_text, english, location))
        return _title_key(title), pairs

    def lookup(self, book_title: str, context: str, word: str) -> tuple[str, str]:
        """(original paragraph, its published translation) for the paragraph(s)
        the context comes from, or ("", "")."""
        source, english, _ = self.lookup_with_location(book_title, context, word)
        return source, english

    def lookup_with_location(self, book_title: str, context: str, word: str) -> tuple[str, str, dict]:
        """Like lookup, plus where in the book the first paragraph is."""
        if not self.books or not context:
            return "", "", {}
        wanted = _title_key(book_title)
        books = sorted(self.books, key=lambda b: b[0] != wanted)  # same title first
        pieces = [_match_key(p) for p in re.split(r"<br>|↔", context)]
        word_key = _match_key(word)
        # The piece holding the looked-up word matters most; skip fragments
        # too short to identify a paragraph.
        pieces = sorted(
            (p.strip(" ,.;:—–-¡!¿?") for p in pieces),
            key=lambda p: word_key not in p,
        )
        found: list[tuple[str, str]] = []
        location: dict = {}
        for piece in pieces:
            if len(piece) < 15:
                continue
            for _, pairs in books:
                match = next(((text, en, loc) for key, text, en, loc in pairs if piece in key), None)
                if match:
                    if match[:2] not in found:
                        found.append(match[:2])
                        location = location or dict(match[2])
                    break
        found = found[:2]
        return (
            self._cap("\n\n".join(text for text, _ in found)),
            self._cap("\n\n".join(en for _, en in found)),
            location,
        )

    @classmethod
    def _cap(cls, text: str) -> str:
        if len(text) > cls.MAX_REFERENCE_CHARS:  # a runaway footnote
            text = text[: cls.MAX_REFERENCE_CHARS].rsplit(" ", 1)[0] + " …"
        return text


def ensure_state_db(path: Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # Enrichment runs in worker threads, which share this connection for the
    # dictionary and etymology caches under DB_LOCK.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS imported (
            occurrence_id TEXT PRIMARY KEY,
            row_checksum TEXT NOT NULL,
            note_id INTEGER,
            imported_at INTEGER NOT NULL,
            last_error TEXT
        );
        CREATE TABLE IF NOT EXISTS enrichment (
            occurrence_id TEXT PRIMARY KEY,
            row_checksum TEXT NOT NULL,
            enrichment_version TEXT NOT NULL,
            llm_model TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            enriched_at INTEGER NOT NULL,
            last_error TEXT
        );
        CREATE TABLE IF NOT EXISTS dictionary_cache (
            cache_key TEXT PRIMARY KEY,
            evidence TEXT NOT NULL,
            fetched_at INTEGER NOT NULL
        );
        -- One Anki note per (language, lemma); the first occurrence is primary.
        CREATE TABLE IF NOT EXISTS note_group (
            group_key TEXT PRIMARY KEY,
            note_id INTEGER NOT NULL,
            primary_occurrence TEXT NOT NULL
        );
        -- Field values last written to each note, to detect edits made in Anki.
        CREATE TABLE IF NOT EXISTS note_written (
            note_id INTEGER PRIMARY KEY,
            fields_json TEXT NOT NULL
        );
        """
    )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(imported)")}
    for column, ddl in (
        ("status", "TEXT"),
        ("group_key", "TEXT"),
        ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("next_retry_at", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in columns:
            conn.execute(f"ALTER TABLE imported ADD COLUMN {column} {ddl}")
    conn.commit()
    # State files from before the rename of the model column.
    columns = [row[1] for row in conn.execute("PRAGMA table_info(enrichment)")]
    if "gemini_model" in columns:
        conn.execute("ALTER TABLE enrichment RENAME COLUMN gemini_model TO llm_model")
        conn.commit()
    return conn


def row_checksum(row: dict[str, str]) -> str:
    """Digest of the row's content. Identical lookups share it, and with it
    their enrichment, whatever their occurrence id or time."""
    keys = ["word", "highlight", "context", "book_title", "context_mode", "reference_translation",
            "reference_source", "paragraph", "translate_paragraph"]
    if row.get("reference_kind"):  # (only when set, so existing rows keep their checksum)
        keys.append("reference_kind")
    # (author and location only change the card, not the enrichment)
    data = "\x1f".join(row.get(k, "") for k in keys)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def import_checksum(row_digest: str, model_name: str, enrich: bool) -> str:
    data = "\x1f".join([
        CHECKSUM_VERSION,
        ENRICHMENT_VERSION if enrich else "no-enrichment",
        model_name if enrich else "",
        row_digest,
    ])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _is_decoration_line(line: str) -> bool:
    return all(
        ch.isspace() or unicodedata.category(ch)[0] in "PSZ" for ch in line
    )


def clean_context(context: str) -> str:
    """Drop leading and trailing lines that are only book decorations, such as
    "↔" or "* * *". Lines are separated by <br> in the TSV."""
    lines = context.split("<br>")
    while lines and _is_decoration_line(lines[0]):
        lines.pop(0)
    while lines and _is_decoration_line(lines[-1]):
        lines.pop()
    return "<br>".join(_strip_edge_symbols(line) for line in lines)


def _strip_edge_symbols(line: str) -> str:
    """Trim symbols (Unicode S* categories, e.g. "↔") and spaces from both
    ends of a line, keeping punctuation such as dashes and quotes."""
    start, end = 0, len(line)
    while start < end and (line[start].isspace() or unicodedata.category(line[start])[0] == "S"):
        start += 1
    while end > start and (line[end - 1].isspace() or unicodedata.category(line[end - 1])[0] == "S"):
        end -= 1
    return line[start:end]


def clean_row(row: dict[str, str]) -> dict[str, str]:
    row = {k: (v or "") for k, v in row.items() if k is not None}
    for key in ("created_at", "updated_at"):
        # Old exports wrote LuaJIT int64 values as "1786508152LL".
        row[key] = re.sub(r"^(\d+)LL$", r"\1", row.get(key, "").strip())
    row["context"] = clean_context(row.get("context", ""))
    # Translations read by the plugin arrive with <br> for line breaks.
    for key in ("reference_translation", "reference_source", "paragraph"):
        row[key] = row.get(key, "").replace("<br>", "\n").strip()
    return row


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    return [clean_row(row) for row in rows if row.get("occurrence_id") and row.get("word")]


def strip_json_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def strip_source_links(value: str) -> str:
    value = re.sub(
        r"\s*\(\s*\[[^\]]+\]\(https?://[^)]+\)\s*\)",
        "",
        value,
    )
    value = re.sub(r"\s*\[[^\]]+\]\(https?://[^)]+\)", "", value)
    value = re.sub(r"\s*\(?https?://[^\s)]+\)?", "", value)
    return value.strip()


def normalize_enrichment(payload: dict) -> dict[str, str]:
    normalized = {}
    for field in MODEL_FIELDS:
        value = payload.get(field, "")
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value if item)
        elif isinstance(value, bool):
            value = "yes" if value else "no"
        elif value is None:
            value = ""
        else:
            value = str(value)
        normalized[field] = strip_source_links(value.strip())
    return normalized


def enforce_evidence_policy(
    enrichment: dict[str, str], has_dictionary_evidence: bool
) -> dict[str, str]:
    correction = enrichment.get("text_correction", "")
    if correction:
        match = re.match(
            r"^(suspected corruption: .+? — exact reading uncertain)", correction
        )
        enrichment["text_correction"] = match.group(1) if match else ""
    if not has_dictionary_evidence:
        enrichment["etymology"] = ""
    return enrichment


REFERENCE_INSTRUCTIONS = """
A published human translation of the paragraph containing the context is supplied below as "Reference translation". It is authoritative for meaning:
- Use it to settle what the target word means here, including regional, colloquial, and figurative senses (e.g. a word that literally means "waters" but here means "the rains"). Prefer its reading over your own when they disagree.
- context_translation: give the part of the reference translation that corresponds to the context, lightly adjusted only so it covers exactly the context (the reference may cover more text, or be freer). Do not invent a different rendering.
- definition and gloss should agree with the sense the reference shows.
- If the reference leaves out or paraphrases away the target word, keep its meaning in context_translation by adding your own rendering of that part in square brackets, e.g. "It wouldn't be wise to haul so much money around [while out on these errands]."
- literal_translation is still your own word-by-word rendering of the context.
- reference_sentence: copy, character for character, the shortest contiguous stretch of the Reference translation that corresponds to the context (usually one sentence). Do not edit or shorten it; it is used to highlight that passage.
"""


PARAGRAPH_INSTRUCTIONS = """
The paragraph the context comes from is supplied below as "Paragraph to translate"; the book has no published translation of it.
- paragraph_translation: a faithful, natural {native} translation of the whole paragraph, consistent with your context_translation.
- reference_sentence: copy, character for character, the stretch of your paragraph_translation that corresponds to the context (usually one sentence). It is used to highlight that passage.
"""


def wants_paragraph_translation(row: dict[str, str]) -> bool:
    return (
        not row.get("reference_translation")
        and row.get("translate_paragraph") == "1"
        and bool(row.get("paragraph", "").strip())
    )


def enrichment_prompt(row: dict[str, str], native: str = DEFAULT_NATIVE_LANGUAGE) -> str:
    """The card request. Everything the learner reads is written in `native`,
    the learner's own language."""
    context = row.get("context") or row.get("word") or ""
    reference = row.get("reference_translation", "").strip()
    paragraph_block = (
        PARAGRAPH_INSTRUCTIONS.replace("{native}", native)
        + f"\nParagraph to translate:\n{row['paragraph'].strip()}\n"
        if wants_paragraph_translation(row)
        else ""
    )
    machine_reference = row.get("reference_kind") == "machine"
    reference_block = (
        (
            "\nReference translation (machine-made, of the surrounding paragraph; "
            f"a guide only, correct it where it is wrong):\n{reference}\n"
            if machine_reference
            else f"\nReference translation (published, of the surrounding paragraph):\n{reference}\n"
        )
        if reference
        else ""
    )
    return f"""You are preparing an Anki vocabulary note, written in {native}, for a language learner whose own language is {native}.

Return strict JSON only, with these exact keys:
source_language, gloss, definition, context_translation, literal_translation, collocation,
idiom, frequency_usefulness, word_family, word_family_meanings,
register_tone, etymology, text_correction, dictionary_lemma, dictionary_pos, reference_sentence,
paragraph_translation.
- reference_sentence: an empty string unless a published translation of the paragraph, or a paragraph to translate, is supplied below.
- paragraph_translation: an empty string unless a paragraph to translate is supplied below.

Requirements:
- source_language: identify the language of the target word as used in the context, using its common English language name. Detect it from the passage; do not infer it from the book title alone. If the passage is mixed-language, report the target word's language. Use "uncertain" only when the contextual language genuinely cannot be determined.
- No external reference tools are available in this call. Set etymology to an empty string rather than answering from memory.
- dictionary_lemma: the canonical dictionary lemma for the target's contextual sense, in the source language. Preserve necessary accents. For a fixed expression, use the headword that a monolingual dictionary would index.
- dictionary_pos: use exactly one of noun, verb, adjective, or adverb for the contextual lemma; use an empty string only if none applies.
- Interpret the target word, word family, register, and etymology within source_language and its exact contextual sense. Do not mix in identically spelled words from other languages or unrelated homonyms.
- gloss: the shortest {native} equivalent of dictionary_lemma (not of the inflected form in the text) in its contextual sense, 1-4 words, like a bilingual dictionary entry. Verbs in their dictionary form (in English: "demorando" -> "to delay"), nouns in the singular ("snore"), adjectives as adjectives ("neoyorquino" -> "New York (adj.)", "close-cropped"). No explanation and no reference to the passage.
- definition: one short {native} sentence on how the target word is used in this exact context (sense, nuance, what it refers to). Do not just repeat the gloss; do not paraphrase the whole passage.
- context_translation: natural {native} translation of the complete context below. Do not truncate; include every clause, person, object, and action in the supplied context.
- literal_translation: literal {native} rendering of the complete context below. It may be less idiomatic, but it must not be shorter than the source context in meaning.
- Preserve ambiguity from the supplied context. Do not invent a person's gender, identity, relationship, or unstated action.
- collocation: only a useful collocation or phrase that appears verbatim in the supplied context and contains the target word. Prefer the shortest intact expression; do not include surrounding text suspected of corruption. If none appears, use an empty string.
- idiom: "idiom: <expression>" for an idiom, "fixed expression: <expression>" for a non-idiomatic fixed expression that should be learned as a whole, or "no". The expression must appear verbatim in the context.
- frequency_usefulness: a concise marker such as common, rare, literary, A2, B2, newspaper word.
- word_family: 2-4 related forms, comma-separated. Do not include unrelated homonyms.
- word_family_meanings: give every form in word_family a brief {native} gloss, in the same order, formatted as "form — gloss; form — gloss". Use an empty string when word_family is empty.
- register_tone: concise labels such as formal, literary, slang, vulgar, bureaucratic, archaic, regional, neutral.
- etymology: use an empty string in this first call. A separate evidence-only step will populate it when a supported dictionary lookup succeeds.
- text_correction: preserve the original context. Do not spend the available search on the book text and never propose an exact replacement automatically. If an error seems likely, say only "suspected corruption: <source text> — exact reading uncertain". Otherwise use an empty string; never silently rewrite unusual but valid language.

{REFERENCE_INSTRUCTIONS if reference else ""}
Target word: {row.get("word", "")}
Selected text: {row.get("highlight", "") or row.get("word", "")}
Book title: {row.get("book_title", "")}
Context:
{context}
{reference_block}{paragraph_block}"""


def etymology_prompt(
    row: dict[str, str], enrichment: dict[str, str], evidence: str,
    native: str = DEFAULT_NATIVE_LANGUAGE,
) -> str:
    if not evidence:
        return model_etymology_prompt(row, enrichment, native)
    return f"""Write a concise {native} etymology for an Anki vocabulary card.

Return strict JSON with the single key etymology.

Requirements:
- Use only the dictionary evidence below. Do not add historical forms, dates, cognates, or source claims from memory.
- Select the homonym and sense matching the supplied context.
- Follow same-language derivation links present in the evidence to the earliest supplied source language and form.
- Connect the historical meaning to the contextual meaning when the evidence supports it.
- Do not include citations, source names, Markdown links, URLs, or attribution.
- Write the etymology in {native}, even though the dictionary evidence may be in another language. Keep source-language forms (e.g. "rapar", Latin "demorari") as quoted words.
- If the evidence does not support the contextual word, return an empty string.

Language: {enrichment.get('source_language', '')}
Target word: {row.get('word', '')}
Contextual definition: {enrichment.get('definition', '')}
Context: {row.get('context', '')}

Dictionary evidence:
{evidence}
"""


def model_etymology_prompt(
    row: dict[str, str], enrichment: dict[str, str], native: str = DEFAULT_NATIVE_LANGUAGE,
) -> str:
    """No dictionary entry is available: the model writes the etymology from
    what it knows, kept to well-established facts."""
    return f"""Write a concise {native} etymology for an Anki vocabulary card. No dictionary entry is available, so rely on well-established etymological knowledge.

Return strict JSON with the single key etymology.

Requirements:
- State only what standard etymological dictionaries agree on. Leave out dates, intermediate forms and cognates you are not sure of; a short, safe etymology is better than a detailed, doubtful one.
- Select the homonym and sense matching the supplied context, and connect the historical meaning to it when that is well established.
- For compounds and derivations, name the parts and what they add.
- Do not include citations, source names, Markdown links, URLs, or attribution.
- Write in {native}. Keep source-language forms as quoted words.
- If the origin is unknown, disputed, or you are not confident, return an empty string.

Language: {enrichment.get('source_language', '')}
Target word: {row.get('word', '')}
Contextual definition: {enrichment.get('definition', '')}
Context: {row.get('context', '')}
"""


def get_enrichment(
    conn: sqlite3.Connection,
    client: OpenAIClient,
    row: dict[str, str],
    digest: str,
    prefetched: dict | None = None,
) -> dict[str, str]:
    occurrence_id = row["occurrence_id"]
    cached = conn.execute(
        """
        SELECT payload_json FROM enrichment
        WHERE row_checksum = ?
          AND enrichment_version = ?
          AND llm_model = ?
          AND last_error IS NULL
        ORDER BY occurrence_id = ? DESC, enriched_at DESC
        LIMIT 1
        """,
        (digest, ENRICHMENT_VERSION, client.cache_model, occurrence_id),
    ).fetchone()
    if cached:
        return normalize_enrichment(json.loads(cached[0]))

    try:
        if prefetched is not None and occurrence_id in prefetched:
            payload = prefetched.pop(occurrence_id)
            if isinstance(payload, BaseException):
                raise payload
        else:
            payload = client.enrich(row)
    except Exception as exc:
        conn.execute(
            """
            INSERT INTO enrichment
                (occurrence_id, row_checksum, enrichment_version, llm_model,
                 payload_json, enriched_at, last_error)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(occurrence_id) DO UPDATE SET
                row_checksum = excluded.row_checksum,
                enrichment_version = excluded.enrichment_version,
                llm_model = excluded.llm_model,
                payload_json = excluded.payload_json,
                enriched_at = excluded.enriched_at,
                last_error = excluded.last_error
            """,
            (
                occurrence_id,
                digest,
                ENRICHMENT_VERSION,
                client.cache_model,
                "{}",
                int(time.time()),
                str(exc),
            ),
        )
        conn.commit()
        raise

    conn.execute(
        """
        INSERT INTO enrichment
            (occurrence_id, row_checksum, enrichment_version, llm_model,
             payload_json, enriched_at, last_error)
        VALUES (?, ?, ?, ?, ?, ?, NULL)
        ON CONFLICT(occurrence_id) DO UPDATE SET
            row_checksum = excluded.row_checksum,
            enrichment_version = excluded.enrichment_version,
            llm_model = excluded.llm_model,
            payload_json = excluded.payload_json,
            enriched_at = excluded.enriched_at,
            last_error = NULL
        """,
        (
            occurrence_id,
            digest,
            ENRICHMENT_VERSION,
            client.cache_model,
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            int(time.time()),
        ),
    )
    conn.commit()
    return payload


def _escape_context(context: str) -> str:
    return html.escape(context).replace("&lt;br&gt;", "<br>")


def _find_highlight(text: str, highlight: str) -> int:
    index = text.find(highlight)
    if index < 0:
        index = text.casefold().find(highlight.casefold())
    return index


def context_html(row: dict[str, str]) -> str:
    """The context, HTML-escaped, with the looked-up text in bold."""
    escaped = _escape_context(row.get("context") or row.get("word") or "")
    highlight = html.escape(row.get("highlight") or row.get("word") or "")
    index = _find_highlight(escaped, highlight) if highlight else -1
    if index < 0:
        return escaped
    end = index + len(highlight)
    return f"{escaped[:index]}<b>{escaped[index:end]}</b>{escaped[end:]}"


def context_blank(row: dict[str, str]) -> str:
    """The context with the looked-up text replaced by a gap, for production cards."""
    escaped = _escape_context(row.get("context") or "")
    highlight = html.escape(row.get("highlight") or row.get("word") or "")
    index = _find_highlight(escaped, highlight) if highlight else -1
    if index < 0:
        return ""
    return f"{escaped[:index]}<b>[…]</b>{escaped[index + len(highlight):]}"


def bitext_fields(row: dict[str, str], enrichment: dict[str, str]) -> dict[str, str]:
    """The bottom block: the book's paragraph next to its published translation,
    or, failing that, next to the model's translation when one was asked for."""
    model_made = not row.get("reference_translation") and bool(enrichment.get("paragraph_translation"))
    translation = row.get("reference_translation") or (
        enrichment.get("paragraph_translation", "") if model_made else ""
    )
    source = row.get("reference_source", "") if not model_made else row.get("paragraph", "")
    # Machine-made either way: by the model for this card, or in the book
    # (a bitextual-epub --translate book).
    machine = model_made or (bool(translation) and row.get("reference_kind") == "machine")
    if not translation:
        return {"PublishedTranslation": "", "PublishedSource": "", "MachineTranslation": ""}
    return {
        "PublishedTranslation": highlight_passage(translation, enrichment.get("reference_sentence", "")),
        "PublishedSource": highlight_passage(
            source, _context_sentence(row), bold=row.get("highlight") or row.get("word", "")
        ),
        "MachineTranslation": "y" if machine else "",
    }


def source_html(row: dict[str, str]) -> str:
    """Title · author, then chapter and position, from what is known."""
    def esc(value: str) -> str:
        return html.escape(value, quote=False)

    sep = '<span class="sep">·</span>'
    head = [f'<span class="title">{esc(row.get("book_title", ""))}</span>'] if row.get("book_title") else []
    if row.get("author"):
        head.append(esc(row["author"]))
    where = []
    chapter = row.get("chapter", "").strip()
    if chapter and _title_key(chapter) != _title_key(row.get("book_title", "")):
        part = f"Chapter {esc(chapter)}" if len(chapter) <= 6 else esc(chapter)
        if row.get("chapter_percent", "").isdigit():
            part += f", {row['chapter_percent']}% in"
        where.append(part)
    if row.get("page", "").strip():
        where.append(f"p. {esc(row['page'].strip())} in print")
    if row.get("book_percent", "").isdigit():
        where.append(f"{row['book_percent']}% through the book")
    lines = [sep.join(head)] if head else []
    if where:
        lines.append(sep.join(where))
    return "<br>".join(lines)


# A sentence end is followed by a space and not by a lowercase word: in
# dialogue such as "—¡Ta, ta! —dijo el cura—." the narration goes on.
SENTENCE_END = re.compile(r"[.!?…]+[»”\"’)\]]*(?=$|\s+(?![—–-]?\s*[^\W\d_A-ZÁÉÍÓÚÜÑÀÈÌÒÙÂÊÎÔÛÇ]))")
MAX_COMPLETED_CONTEXT = 700


def complete_sentence(context: str, paragraph: str) -> str:
    """The context extended to whole sentences, using the paragraph it comes
    from. Backfilled lookups only kept a fixed number of words around the
    word, so they often start or end mid-sentence. Unchanged when the
    context cannot be found in the paragraph."""
    if not context or not paragraph:
        return context
    flat = " ".join(context.replace("<br>", " ").replace("↔", " ").split()).strip(" ,;:")
    pattern = _flexible_pattern(flat)
    match = pattern.search(paragraph) if pattern else None
    if not match:
        return context
    start = 0
    # Search the whole paragraph: whether a mark ends a sentence depends on
    # the text after it, which may lie past the match start.
    for end_mark in SENTENCE_END.finditer(paragraph):
        if end_mark.end() > match.start():
            break
        start = end_mark.end()
    start = max(start, paragraph.rfind("\n", 0, match.start()) + 1)
    end_mark = SENTENCE_END.search(paragraph, max(match.end() - 1, match.start()))
    end = end_mark.end() if end_mark else len(paragraph)
    newline = paragraph.find("\n", match.end())
    if newline != -1:
        end = min(end, newline)
    full = paragraph[start:end].strip()
    if len(full) < len(flat) or len(full) > max(MAX_COMPLETED_CONTEXT, len(flat)):
        return context
    return full


def front_hint(row: dict[str, str]) -> str:
    """Title and chapter, without positions (those are on the back)."""
    title = row.get("book_title", "").strip()
    if not title:
        return ""
    hint = f"<i>{html.escape(title, quote=False)}</i>"
    chapter = row.get("chapter", "").strip()
    if chapter and _title_key(chapter) != _title_key(title):
        chapter = html.escape(chapter, quote=False)
        hint += f" · Chapter {chapter}" if len(chapter) <= 6 else f" · {chapter}"
    return hint


def _context_sentence(row: dict[str, str]) -> str:
    """The context, to find it inside the original paragraph. Line breaks
    are kept: they mark where a part may be highlighted on its own."""
    lines = row.get("context", "").replace("<br>", "\n").replace("↔", "").split("\n")
    return "\n".join(" ".join(line.split()) for line in lines if line.strip())


def _flexible_pattern(passage: str) -> re.Pattern | None:
    """A regex finding the passage despite differences in whitespace and quote
    style between the paragraph and the passage."""
    words = passage.split()
    if not words:
        return None
    quotes = "\"“”«»‘’'"

    def word_pattern(word: str) -> str:
        return "".join(f"[{re.escape(quotes)}]" if ch in quotes else re.escape(ch) for ch in word)

    return re.compile(r"\s+".join(word_pattern(w) for w in words), re.I)


def highlight_passage(paragraph: str, passage: str, bold: str = "") -> str:
    """The paragraph as HTML, with the passage in <mark> and, inside it, the
    looked-up text in bold. Without a match, the paragraph is returned plain
    (escaped), so a wrong highlight never appears."""
    if not paragraph:
        return ""
    pattern = _flexible_pattern(passage.strip()) if passage else None
    match = pattern.search(paragraph) if pattern else None
    if not match and passage:
        # The context may be clipped at the start or end: try its longest
        # stretch between sentence marks that still holds the looked-up word.
        pieces = sorted(re.split(r"(?<=[.!?…:;])\s+|\n", passage), key=len, reverse=True)
        for piece in pieces:
            if len(piece) >= 15 and (not bold or bold.casefold() in piece.casefold()):
                pattern = _flexible_pattern(piece.strip(" ,;:"))
                match = pattern.search(paragraph) if pattern else None
                if match:
                    break

    def render(text: str) -> str:
        return html.escape(text, quote=False).replace("\n", "<br>")

    if not match:
        return render(paragraph)
    inner = render(match.group(0))
    if bold:
        escaped_bold = html.escape(bold, quote=False)
        index = inner.casefold().find(escaped_bold.casefold())
        if index >= 0:
            end = index + len(escaped_bold)
            inner = f"{inner[:index]}<b>{inner[index:end]}</b>{inner[end:]}"
    return f"{render(paragraph[:match.start()])}<mark>{inner}</mark>{render(paragraph[match.end():])}"


def tag_slug(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^\w]+", "_", value.casefold()).strip("_")
    return value[:60]


def note_tags(row: dict[str, str], enrichment: dict[str, str]) -> list[str]:
    tags = ["koreader_vocab"]
    language = tag_slug(enrichment.get("source_language", ""))
    if language and language != "uncertain":
        tags.append(f"lang::{language}")
    book = tag_slug(row.get("book_title", ""))
    if book:
        tags.append(f"book::{book}")
    return tags


def group_key(row: dict[str, str], enrichment: dict[str, str]) -> str:
    """Occurrences of the same lemma in the same language share one note."""
    lemma = enrichment.get("dictionary_lemma") or row.get("highlight") or row.get("word", "")
    language = enrichment.get("source_language") or "unknown"
    return f"{language.casefold()}\x1f{lemma.strip().casefold()}"


def ensure_anki_shape(
    anki: AnkiConnect, deck: str, model: str, production: bool = False, front_hint: bool = True
) -> None:
    css = CARD_CSS + ("" if front_hint else NO_FRONT_HINT_CSS)
    decks = anki.call("deckNames")
    if deck not in decks:
        anki.call("createDeck", deck=deck)

    templates = CARD_TEMPLATES + ([PRODUCTION_TEMPLATE] if production else [])
    models = anki.call("modelNames")
    if model not in models:
        anki.call(
            "createModel",
            modelName=model,
            inOrderFields=FIELDS,
            css=css,
            cardTemplates=templates,
        )
        return

    existing_fields = set(anki.call("modelFieldNames", modelName=model))
    for field in FIELDS:
        if field not in existing_fields:
            anki.call("modelFieldAdd", modelName=model, fieldName=field)
    existing_templates = anki.call("modelTemplates", modelName=model) or {}
    if "Production" in existing_templates and PRODUCTION_TEMPLATE["Name"] not in existing_templates:
        # The card type's earlier name.
        anki.call("modelTemplateRename", modelName=model, oldTemplateName="Production",
                  newTemplateName=PRODUCTION_TEMPLATE["Name"])
        existing_templates = anki.call("modelTemplates", modelName=model) or {}
    if production and PRODUCTION_TEMPLATE["Name"] not in existing_templates:
        anki.call("modelTemplateAdd", modelName=model, template=PRODUCTION_TEMPLATE)
    template_map = dict(CARD_TEMPLATE_MAP)
    if PRODUCTION_TEMPLATE["Name"] in existing_templates or production:
        template_map[PRODUCTION_TEMPLATE["Name"]] = {
            "Front": PRODUCTION_TEMPLATE["Front"],
            "Back": PRODUCTION_TEMPLATE["Back"],
        }
    try:
        anki.call("updateModelTemplates", model={"name": model, "templates": template_map})
        anki.call("updateModelStyling", model={"name": model, "css": css})
    except RuntimeError as exc:
        log(f"could not refresh Anki model template: {exc}")


def find_existing_note(anki: AnkiConnect, occurrence_id: str) -> int | None:
    found = anki.call("findNotes", query=f'"OccurrenceId:{occurrence_id}"')
    if found:
        return int(found[0])
    return None


def note_info(anki: AnkiConnect, note_id: int) -> dict | None:
    """The note's fields and tags, or None when it no longer exists."""
    info = anki.call("notesInfo", notes=[note_id])
    if not info or not info[0] or "fields" not in info[0]:
        return None
    return info[0]


def note_fields(
    row: dict[str, str],
    enrichment: dict[str, str],
    model_name: str,
    production: bool = False,
) -> dict[str, str]:
    def esc(value: str) -> str:
        return html.escape(value or "", quote=False)

    return {
        "OccurrenceId": esc(row.get("occurrence_id", "")),
        "SourceLanguage": esc(enrichment.get("source_language", "")),
        "Word": esc(row.get("word", "")),
        "Lemma": esc(enrichment.get("dictionary_lemma", "")),
        "PartOfSpeech": esc(enrichment.get("dictionary_pos", "")),
        "Gloss": esc(enrichment.get("gloss", "")),
        "Highlight": esc(row.get("highlight") or row.get("word", "")),
        "Context": _escape_context(row.get("context", "")),
        "ContextHtml": context_html(row),
        "ContextBlank": context_blank(row),
        "Definition": esc(enrichment.get("definition", "")),
        "ContextTranslation": esc(enrichment.get("context_translation", "")),
        "LiteralTranslation": esc(enrichment.get("literal_translation", "")),
        "Collocation": esc(enrichment.get("collocation", "")),
        # "no" says nothing; the line is hidden when empty.
        "Idiom": "" if enrichment.get("idiom", "").strip().casefold() in ("no", "none") else esc(enrichment.get("idiom", "")),
        "FrequencyUsefulness": esc(enrichment.get("frequency_usefulness", "")),
        "WordFamily": esc(enrichment.get("word_family", "")),
        "WordFamilyMeanings": esc(enrichment.get("word_family_meanings", "")),
        "RegisterTone": esc(enrichment.get("register_tone", "")),
        "Etymology": esc(enrichment.get("etymology", "")),
        "EtymologyNote": "unverified" if enrichment.get("etymology_unverified") and enrichment.get("etymology") else "",
        "TextCorrection": esc(enrichment.get("text_correction", "")),
        "BookTitle": esc(row.get("book_title", "")),
        "ContextMode": esc(row.get("context_mode", "")),
        "CreatedAt": esc(row.get("created_at", "")),
        "EnrichmentModel": esc(model_name),
        "Production": "y" if production else "",
        **bitext_fields(row, enrichment),
        "Source": source_html(row),
        "FrontHint": front_hint(row),
    }


def write_note_fields(
    conn: sqlite3.Connection,
    anki: AnkiConnect,
    note_id: int,
    fields: dict[str, str],
    info: dict | None = None,
) -> list[str]:
    """Update a note, leaving alone every field changed in Anki since the
    importer last wrote it. A note tagged "edited" is not touched at all.
    Returns the names of the fields kept as edited."""
    info = info or note_info(anki, note_id)
    if info is None:
        raise RuntimeError(f"note {note_id} no longer exists")
    if EDITED_TAG in info.get("tags", []):
        return list(fields)
    current = {name: value["value"] for name, value in info["fields"].items()}
    stored = conn.execute(
        "SELECT fields_json FROM note_written WHERE note_id = ?", (note_id,)
    ).fetchone()
    written = json.loads(stored[0]) if stored else None

    to_write = {}
    kept = []
    for name, value in fields.items():
        if name not in current:
            continue
        if written is None:
            # Notes from before edit tracking: refreshed once, unless tagged.
            unedited = True
        elif name not in written:
            # A field the importer has never written: only fill it if empty.
            unedited = current[name] == ""
        else:
            unedited = current[name] == written[name]
        if current[name] == value:
            continue
        if unedited:
            to_write[name] = value
        else:
            kept.append(name)

    if to_write:
        anki.call("updateNoteFields", note={"id": note_id, "fields": to_write})
    new_written = dict(written or {})
    new_written.update(to_write)
    conn.execute(
        """
        INSERT INTO note_written (note_id, fields_json) VALUES (?, ?)
        ON CONFLICT(note_id) DO UPDATE SET fields_json = excluded.fields_json
        """,
        (note_id, json.dumps(new_written, ensure_ascii=False, sort_keys=True)),
    )
    return kept


def remember_added_note(conn: sqlite3.Connection, note_id: int, fields: dict[str, str]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO note_written (note_id, fields_json) VALUES (?, ?)",
        (note_id, json.dumps(fields, ensure_ascii=False, sort_keys=True)),
    )


def retire_note(anki: AnkiConnect, note_id: int, tag: str) -> None:
    """Suspend a note's cards and tag it, instead of deleting it."""
    cards = anki.call("findCards", query=f"nid:{note_id}")
    if cards:
        anki.call("suspend", cards=cards)
    anki.call("addTags", notes=[note_id], tags=tag)


def restore_note(anki: AnkiConnect, note_id: int, tag: str) -> None:
    cards = anki.call("findCards", query=f"nid:{note_id}")
    if cards:
        anki.call("unsuspend", cards=cards)
    anki.call("removeTags", notes=[note_id], tags=tag)


def exact_repeat_key(row: dict[str, str]) -> str:
    """Identifies the same word looked up in the same sentence."""
    context = " ".join(row.get("context", "").replace("<br>", " ").split()).casefold()
    return f"same\x1f{row.get('word', '').casefold()}\x1f{context}"


def record_import(
    conn: sqlite3.Connection,
    occurrence_id: str,
    checksum: str,
    note_id: int | None,
    status: str,
    key: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO imported
            (occurrence_id, row_checksum, note_id, imported_at, last_error,
             status, group_key, attempts, next_retry_at)
        VALUES (?, ?, ?, ?, NULL, ?, ?, 0, 0)
        ON CONFLICT(occurrence_id) DO UPDATE SET
            row_checksum = excluded.row_checksum,
            note_id = excluded.note_id,
            imported_at = excluded.imported_at,
            last_error = NULL,
            status = excluded.status,
            group_key = excluded.group_key,
            attempts = 0,
            next_retry_at = 0
        """,
        (occurrence_id, checksum, note_id, int(time.time()), status, key),
    )


class RowFilter:
    """Which lookups to turn into notes: from a date on, and only some books
    (title contains any of `books`, none of `skip_books`; case ignored).
    Rows left out stay in the export and are not treated as removed, so
    notes made before a filter was added are kept."""

    def __init__(self, since: int = 0, books: list[str] | None = None,
                 skip_books: list[str] | None = None) -> None:
        self.since = since
        self.books = [b.casefold() for b in (books or []) if b]
        self.skip_books = [b.casefold() for b in (skip_books or []) if b]

    def wants(self, row: dict[str, str]) -> bool:
        created = row.get("created_at", "")
        if self.since and created.isdigit() and int(created) < self.since:
            return False
        title = row.get("book_title", "").casefold()
        if self.books and not any(b in title for b in self.books):
            return False
        return not any(b in title for b in self.skip_books)


# rae: Real Academia Española (rae-api.com), Spanish words only.
# portail-lexical: CNRTL's portail-lexical.fr, French words only.
# wiktionary: Wiktionary via kaikki.org, every language.
# model: the language model, always last, marked unverified.
ETYMOLOGY_SOURCES = ("rae", "portail-lexical", "wiktionary", "model")
DEFAULT_ETYMOLOGY_SOURCES = ("rae", "portail-lexical", "wiktionary")


def parse_etymology_sources(value) -> list[str]:
    """A comma-separated string (command line) or a list (config file)."""
    items = value if isinstance(value, list) else str(value).split(",")
    items = [str(item).strip().lower() for item in items if str(item).strip()]
    if items == ["none"]:
        return []
    unknown = [item for item in items if item not in ETYMOLOGY_SOURCES]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown etymology source(s) {', '.join(unknown)}; use {', '.join(ETYMOLOGY_SOURCES)} or none")
    return list(dict.fromkeys(items))


def parse_date(value: str) -> int:
    """A YYYY-MM-DD date (local midnight) as a timestamp."""
    try:
        return int(datetime.strptime(value, "%Y-%m-%d").timestamp())
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value!r}") from None


class Importer:
    """Turns TSV rows into Anki notes: enrich, group by lemma, then add or
    update the group's note."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        anki: AnkiConnect,
        client: OpenAIClient | None,
        deck: str,
        model: str,
        skip_languages: list[str] | None = None,
        production: bool = False,
        bitext: BitextIndex | None = None,
        row_filter: RowFilter | None = None,
        workers: int = 1,
    ) -> None:
        self.workers = max(1, workers)
        self.prefetched: dict = {}
        self.row_filter = row_filter or RowFilter()
        self.conn = conn
        self.anki = anki
        self.client = client
        self.deck = deck
        self.model = model
        self.skip_languages = {lang.casefold() for lang in (skip_languages or [])}
        self.production = production
        self.bitext = bitext
        self.rows_by_id: dict[str, dict[str, str]] = {}
        self.touched_lemmas: set[str] = set()
        self.llm_paused_until = 0.0

    @property
    def model_name(self) -> str:
        return self.client.cache_model if self.client else ""

    def _pending(self, row: dict[str, str]):
        """(digest, checksum, existing state, was_removed) when the row needs
        work, or None when it is up to date or waiting for a retry."""
        digest = row_checksum(row)
        checksum = import_checksum(digest, self.model_name, self.client is not None)
        existing = self.conn.execute(
            """
            SELECT row_checksum, note_id, status, last_error, next_retry_at
            FROM imported WHERE occurrence_id = ?
            """,
            (row["occurrence_id"],),
        ).fetchone()
        was_removed = False
        if existing:
            old_checksum, _, status, last_error, next_retry_at = existing
            if status == "deleted_in_anki":
                return None
            was_removed = status == "removed"
            if last_error is not None and next_retry_at > time.time():
                return None
            if last_error is None and old_checksum == checksum and not was_removed:
                return None
        return digest, checksum, existing, was_removed

    def _has_cached_enrichment(self, row: dict[str, str], digest: str) -> bool:
        return self.conn.execute(
            """
            SELECT 1 FROM enrichment
            WHERE row_checksum = ? AND enrichment_version = ? AND llm_model = ? AND last_error IS NULL
            LIMIT 1
            """,
            (digest, ENRICHMENT_VERSION, self.client.cache_model),
        ).fetchone() is not None

    def prefetch(self, rows: list[dict[str, str]]) -> None:
        """Enrich the rows that need it in parallel (the slow part: language
        model and dictionary requests). Anki and the state database are then
        updated one row at a time as before."""
        self.prefetched = {}
        if not self.client or self.workers <= 1:
            return
        todo = []
        for row in rows:
            pending = self._pending(row)
            if pending and not self._has_cached_enrichment(row, pending[0]):
                todo.append(row)
        if len(todo) < 2:
            return

        def work(row):
            try:
                return row["occurrence_id"], self.client.enrich(row)
            except Exception as exc:  # handed to get_enrichment, which records it
                return row["occurrence_id"], exc

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for occurrence_id, result in pool.map(work, todo):
                self.prefetched[occurrence_id] = result

    def import_row(self, row: dict[str, str]) -> bool:
        occurrence_id = row["occurrence_id"]
        pending = self._pending(row)
        if pending is None:
            return False
        digest, checksum, existing, was_removed = pending

        enrichment = (
            get_enrichment(self.conn, self.client, row, digest, self.prefetched)
            if self.client
            else normalize_enrichment({})
        )
        own_note = self._own_note(occurrence_id, existing)
        if own_note == "deleted":
            # The note was deleted in Anki: respect that, do not recreate it.
            record_import(self.conn, occurrence_id, checksum, None, "deleted_in_anki", None)
            self.conn.commit()
            return False

        language = enrichment.get("source_language", "").casefold()
        if language in self.skip_languages:
            if own_note:
                retire_note(self.anki, own_note, SKIPPED_TAG)
            record_import(self.conn, occurrence_id, checksum, None, "skipped", None)
            self.conn.commit()
            return True

        key = group_key(row, enrichment)
        # The same sentence looked up again would make an identical card: it
        # shares the earlier note and only adds to the lookup count.
        same = exact_repeat_key(row)
        earlier = self.conn.execute(
            "SELECT note_id, primary_occurrence FROM note_group WHERE group_key = ?", (same,)
        ).fetchone()
        if earlier and earlier[1] != occurrence_id and note_info(self.anki, earlier[0]):
            earlier_note = earlier[0]
            if own_note and own_note != earlier_note:
                retire_note(self.anki, own_note, MERGED_TAG)
            if was_removed:
                restore_note(self.anki, earlier_note, REMOVED_TAG)
            record_import(self.conn, occurrence_id, checksum, earlier_note, "duplicate", key)
            self.touched_lemmas.add(key)
            self.conn.commit()
            return True

        fields = note_fields(row, enrichment, self.model_name, self.production)
        tags = note_tags(row, enrichment)
        if own_note:
            kept = write_note_fields(self.conn, self.anki, own_note, fields)
            if kept:
                log(f"note {own_note}: kept edited field(s) {', '.join(kept)}")
            self.anki.call("addTags", notes=[own_note], tags=" ".join(tags))
            note_id = own_note
        else:
            note_id = self.anki.call(
                "addNote",
                note={
                    "deckName": self.deck,
                    "modelName": self.model,
                    "fields": fields,
                    "tags": tags,
                    "options": {"allowDuplicate": False, "duplicateScope": "deck"},
                },
            )
            remember_added_note(self.conn, note_id, fields)
        if was_removed:
            restore_note(self.anki, note_id, REMOVED_TAG)
        self.conn.execute(
            """
            INSERT INTO note_group (group_key, note_id, primary_occurrence) VALUES (?, ?, ?)
            ON CONFLICT(group_key) DO UPDATE SET
                note_id = excluded.note_id, primary_occurrence = excluded.primary_occurrence
            """,
            (same, note_id, occurrence_id),
        )
        record_import(self.conn, occurrence_id, checksum, note_id, "primary", key)
        self.touched_lemmas.add(key)
        self.conn.commit()
        return True

    def refresh_lookup_counts(self) -> None:
        """Write "looked up N times" on every note of each lemma that got a new
        lookup in this pass. Each lookup has its own note (exact repeats of a
        sentence share one), so the count spans the lemma's notes."""
        for key in sorted(self.touched_lemmas):
            members = self.conn.execute(
                """
                SELECT occurrence_id, note_id FROM imported
                WHERE group_key = ? AND status IN ('primary', 'duplicate') AND note_id IS NOT NULL
                """,
                (key,),
            ).fetchall()

            def when(occurrence_id: str) -> int:
                created = (self.rows_by_id.get(occurrence_id) or {}).get("created_at", "")
                return int(created) if created.isdigit() else 0

            order = sorted(members, key=lambda m: (when(m[0]), m[0]))
            count = len(order)
            first = when(order[0][0]) if order else 0
            first_seen = {}
            for index, (_, note_id) in enumerate(order, 1):
                first_seen.setdefault(note_id, index)
            for note_id, index in first_seen.items():
                info = ""
                if count > 1:
                    info = f"Looked up {count} times · this is #{index}"
                    if first:
                        info += f" · first on {time.strftime('%Y-%m-%d', time.localtime(first))}"
                if note_info(self.anki, note_id):
                    write_note_fields(self.conn, self.anki, note_id, {"LookupInfo": info})
            self.conn.commit()
        self.touched_lemmas.clear()

    def needs_rerun(self) -> bool:
        """True once an LLM pause has run out, so the main loop tries again
        even though the TSV has not changed."""
        return self.llm_paused_until != 0.0 and time.time() >= self.llm_paused_until

    def _own_note(self, occurrence_id: str, existing) -> int | str | None:
        """This occurrence's own note: an id, "deleted" if it was deleted in
        Anki, or None if it never had one."""
        if existing and existing[1] and existing[2] in (None, "primary"):
            note_id = int(existing[1])
            return note_id if note_info(self.anki, note_id) else "deleted"
        if existing and existing[2] in ("duplicate", "skipped"):
            return None
        return find_existing_note(self.anki, occurrence_id)

    def attach_references(self, rows: list[dict[str, str]]) -> None:
        """Add the published translation of each row's paragraph, when a
        bilingual EPUB of the book is available (and the TSV has none), and
        extend clipped contexts to whole sentences."""
        if self.bitext:
            self.bitext.refresh()
        for row in rows:
            if self.bitext:
                self._attach_bitext(row)
            if row.get("context_mode") != "paragraph":
                paragraph = row.get("reference_source") or row.get("paragraph", "")
                row["context"] = complete_sentence(row.get("context", ""), paragraph)

    def _attach_bitext(self, row: dict[str, str]) -> None:
        source, english, location = self.bitext.lookup_with_location(
            row.get("book_title", ""), row.get("context", ""), row.get("word", "")
        )
        kind = location.pop("reference_kind", "")
        if not row.get("reference_translation"):
            row["reference_translation"] = english
            row["reference_source"] = source if english else ""
            if english and kind:
                row["reference_kind"] = kind
        # The plugin's own location wins; the EPUB fills in what it lacks.
        for key, value in location.items():
            if value and not row.get(key):
                row[key] = value

    def run(self, rows: list[dict[str, str]]) -> int:
        self.attach_references(rows)
        self.rows_by_id = {row["occurrence_id"]: row for row in rows}
        if self.client and time.time() < self.llm_paused_until:
            return 0
        self.llm_paused_until = 0.0
        # Oldest first, so the first lookup of a lemma becomes its note.
        wanted = [row for row in rows if self.row_filter.wants(row)]
        ordered = sorted(wanted, key=lambda r: (r.get("created_at") or "0").zfill(12))
        imported = 0
        stop = False
        batch_size = self.workers * 4
        for start in range(0, len(ordered), batch_size):
            batch = ordered[start:start + batch_size]
            self.prefetch(batch)
            for row in batch:
                try:
                    if self.import_row(row):
                        imported += 1
                except (AnkiUnavailable, AnkiEditorBusy):
                    raise
                except LLMQuotaExhausted as exc:
                    # Not the row's fault: leave it untouched so it runs first later.
                    self.llm_paused_until = time.time() + LLM_QUOTA_PAUSE
                    notify("vocabanki: import paused", f"{exc}. Trying again in an hour.")
                    stop = True
                    break
                except LLMRateLimitError as exc:
                    record_import_error(self.conn, row, exc)
                    log(f"LLM queue paused at row {row['occurrence_id']}: {exc}")
                    stop = True
                    break
                except Exception as exc:
                    attempts = record_import_error(self.conn, row, exc)
                    log(f"row {row['occurrence_id']} ({row.get('word', '')}) failed, attempt {attempts}: {exc}")
            if stop:
                break
        self.prefetched = {}
        imported += self.retire_removed()
        self.refresh_lookup_counts()
        return imported

    def retire_removed(self) -> int:
        """Suspend notes none of whose occurrences are in the TSV any more
        (the word was removed in KOReader)."""
        present = set(self.rows_by_id)
        active = self.conn.execute(
            """
            SELECT occurrence_id, note_id, group_key FROM imported
            WHERE status IN ('primary', 'duplicate') AND note_id IS NOT NULL
            """
        ).fetchall()
        if not active:
            return 0
        if len(present) < len(active) * MIN_PRESENT_SHARE_FOR_REMOVALS:
            log(
                f"TSV has {len(present)} rows but {len(active)} are imported; "
                "not applying removals in case the file is incomplete"
            )
            return 0
        by_note: dict[int, list[tuple[str, str]]] = {}
        for occurrence_id, note_id, key in active:
            by_note.setdefault(note_id, []).append((occurrence_id, key))
        retired = 0
        for note_id, occurrences in by_note.items():
            if any(o in present for o, _ in occurrences):
                continue
            if note_info(self.anki, note_id):
                retire_note(self.anki, note_id, REMOVED_TAG)
                retired += 1
            self.conn.execute(
                """
                UPDATE imported SET status = 'removed'
                WHERE note_id = ? AND status IN ('primary', 'duplicate')
                """,
                (note_id,),
            )
            self.touched_lemmas.update(key for _, key in occurrences if key)
            self.conn.commit()
        return retired


def record_import_error(conn: sqlite3.Connection, row: dict[str, str], exc: Exception) -> int:
    """Record a failure and push the next attempt back exponentially, so a
    persistently failing row does not cost an LLM call on every pass."""
    previous = conn.execute(
        "SELECT attempts FROM imported WHERE occurrence_id = ?", (row["occurrence_id"],)
    ).fetchone()
    attempts = (previous[0] if previous else 0) + 1
    delay = min(ROW_RETRY_MAX_DELAY, ROW_RETRY_BASE_DELAY * (2 ** (attempts - 1)))
    now = int(time.time())
    conn.execute(
        """
        INSERT INTO imported
            (occurrence_id, row_checksum, note_id, imported_at, last_error, attempts, next_retry_at)
        VALUES (?, '', NULL, ?, ?, ?, ?)
        ON CONFLICT(occurrence_id) DO UPDATE SET
            imported_at = excluded.imported_at,
            last_error = excluded.last_error,
            attempts = excluded.attempts,
            next_retry_at = excluded.next_retry_at
        """,
        (row["occurrence_id"], now, str(exc), attempts, now + int(delay)),
    )
    conn.commit()
    return attempts


def due_retries(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT count(*) FROM imported WHERE last_error IS NOT NULL AND next_retry_at <= ?",
        (int(time.time()),),
    ).fetchone()[0]


def notify(summary: str, body: str) -> None:
    """Log, and show a desktop notification where one is available
    (notify-send on Linux, osascript on macOS; elsewhere only the log)."""
    log(f"{summary}: {body}")
    if shutil.which("notify-send"):
        command = ["notify-send", "--app-name=vocabanki", summary, body]
    elif sys.platform == "darwin" and shutil.which("osascript"):
        script = f"display notification {json.dumps(body)} with title {json.dumps(summary)}"
        command = ["osascript", "-e", script]
    else:
        return
    try:
        subprocess.run(command, check=False, timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


class Watchdog:
    """Warns when the KOReader plugin has gone quiet. The plugin writes a
    heartbeat file next to the TSV at least once a day while KOReader runs;
    an old heartbeat means it is not running, or was removed by an update."""

    def __init__(self, heartbeat: Path, stale_days: float, status_path: Path) -> None:
        self.heartbeat = heartbeat
        self.stale_seconds = stale_days * 86400
        self.status_path = status_path
        self.last_warning = 0.0

    def heartbeat_age(self) -> float | None:
        try:
            return time.time() - self.heartbeat.stat().st_mtime
        except FileNotFoundError:
            return None

    def check(self) -> None:
        age = self.heartbeat_age()
        if age is None or age < self.stale_seconds:
            return
        if time.time() - self.last_warning < 86400:
            return
        self.last_warning = time.time()
        notify(
            "vocabanki: no news from KOReader",
            f"The KOReader plugin has not written its daily heartbeat for {age / 86400:.0f} days "
            f"({self.heartbeat}). Check that the plugin is still installed and recording, and that "
            "the export file still syncs here.",
        )

    def write_status(self, **status) -> None:
        age = self.heartbeat_age()
        status["heartbeat_age_days"] = round(age / 86400, 2) if age is not None else None
        status["updated_at"] = int(time.time())
        try:
            self.status_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.status_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            tmp.replace(self.status_path)
        except OSError as exc:
            log(f"could not write status file: {exc}")


def input_signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def load_config(path: Path) -> dict:
    """Option defaults from a TOML file: keys are the long option names
    without the dashes ("llm-model" or "llm_model")."""
    if not path.exists():
        return {}
    with path.open("rb") as f:
        data = tomllib.load(f)
    return {key.replace("-", "_"): value for key, value in data.items()}


# Older option names, still accepted on the command line and in the config file.
RENAMED_SETTINGS = {
    "model": "note_type",
    "no_enrich": "no_llm",
    "bitext": "bilingual_books",
    "bilingual_book": "bilingual_books",
    "production_cards": "fill_in_cards",
    "stale_days": "warn_after_days",
    "openai_env": "env_file",
    "openai_model": "llm_model",
    "skip_language": "skip_languages",
    "book": "books",
    "skip_book": "skip_books",
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    known, _ = pre.parse_known_args(argv)

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, metavar="FILE",
                        help="settings file (default: %(default)s)")

    files = parser.add_argument_group("files and Anki")
    files.add_argument("--input", type=Path, default=DEFAULT_INPUT, metavar="FILE",
                       help="the file the KOReader plugin exports (vocabulary_anki.tsv), "
                            "wherever your sync puts it (default: %(default)s)")
    files.add_argument("--state", type=Path, default=DEFAULT_STATE, metavar="FILE",
                       help="the importer's own database: what was imported, cached explanations "
                            "(default: %(default)s)")
    files.add_argument("--anki-url", default=DEFAULT_ANKI_URL, metavar="URL",
                       help="AnkiConnect's address (default: %(default)s)")
    files.add_argument("--deck", default=DEFAULT_DECK,
                       help="Anki deck for new cards (default: %(default)s)")
    files.add_argument("--note-type", "--model", dest="note_type", default=DEFAULT_MODEL, metavar="NAME",
                       help="Anki note type, created if missing (default: %(default)s)")

    llm = parser.add_argument_group("language model")
    llm.add_argument("--llm-provider", choices=sorted(API_KEY_NAMES), default="openai",
                     help="openai, openrouter, or compatible: any OpenAI-compatible server, "
                          "such as a local Ollama (set --llm-base-url) (default: %(default)s)")
    llm.add_argument("--llm-model", "--openai-model", dest="llm_model", default=DEFAULT_LLM_MODEL,
                     metavar="ID", help="model id, e.g. openai/gpt-6-luna on OpenRouter (default: %(default)s)")
    llm.add_argument("--llm-base-url", default="", metavar="URL",
                     help="server address for --llm-provider compatible, e.g. http://localhost:11434/v1")
    llm.add_argument("--env-file", "--openai-env", dest="env_file", type=Path, default=DEFAULT_ENV_FILE,
                     metavar="FILE", help="file with the API key as NAME=value lines: OPENAI_API_KEY, "
                     "OPENROUTER_API_KEY or LLM_API_KEY; the environment wins (default: %(default)s)")
    llm.add_argument("--no-llm", "--no-enrich", dest="no_llm", action="store_true",
                     help="make cards without the language model: sentence and book only, no explanations")
    llm.add_argument("--workers", type=int, default=6, metavar="N",
                     help="requests to run at once (default: %(default)s; 1 = one at a time)")
    llm.add_argument("--llm-min-interval", type=float, default=DEFAULT_LLM_MIN_INTERVAL, metavar="SECONDS",
                     help="minimum time between the starts of two requests (default: %(default)s)")
    llm.add_argument("--llm-max-retries", type=int, default=DEFAULT_LLM_MAX_RETRIES, metavar="N",
                     help="retries when the provider says to slow down (default: %(default)s)")

    cards = parser.add_argument_group("what goes on the cards")
    cards.add_argument("--native-language", default=DEFAULT_NATIVE_LANGUAGE, metavar="LANGUAGE",
                       help="the language explanations and translations are written in (default: %(default)s)")
    cards.add_argument(
        "--etymology-sources", type=parse_etymology_sources, default=list(DEFAULT_ETYMOLOGY_SOURCES),
        metavar="LIST",
        help="where etymologies come from, tried in order until one has an entry, comma-separated: "
             "rae (Spanish words, rae-api.com), portail-lexical (French words, portail-lexical.fr), "
             "wiktionary (every language, kaikki.org), model (the language model; always last, "
             "marked unverified). 'none' for no etymologies. Default: rae,portail-lexical,wiktionary")
    cards.add_argument("--bilingual-book", "--bitext", dest="bilingual_books", action="append", type=Path,
                       default=None, metavar="PATH",
                       help="a bilingual EPUB made by bitextual-epub, or a folder of them, to find the "
                            "published translation for lookups exported without one (repeatable)")
    cards.add_argument("--front-hint", action=argparse.BooleanOptionalAction, default=True,
                       help="show the book and chapter under the sentence on the front (default: on)")
    cards.add_argument("--fill-in-cards", "--production-cards", dest="fill_in_cards", action="store_true",
                       help="also make a fill-in-the-word card for each note (adds a card type, "
                            "which makes Anki ask for one full sync)")

    choose = parser.add_argument_group("which lookups become cards")
    choose.add_argument("--since", type=parse_date, default=0, metavar="YYYY-MM-DD",
                        help="only lookups from this date on")
    choose.add_argument("--book", "--books", action="append", dest="books", default=None, metavar="TEXT",
                        help="only books whose title contains TEXT (repeatable)")
    choose.add_argument("--skip-book", action="append", dest="skip_books", default=None, metavar="TEXT",
                        help="no books whose title contains TEXT (repeatable)")
    choose.add_argument("--skip-language", action="append", dest="skip_languages", metavar="LANGUAGE",
                        help="leave out lookups in this language (repeatable; default: the native "
                             "language; 'none' keeps every language)")

    run = parser.add_argument_group("running")
    run.add_argument("--once", action="store_true", help="import once and exit (for cron, launchd, Task Scheduler)")
    run.add_argument("--interval", type=float, default=30.0, metavar="SECONDS",
                     help="without --once: how often to check the file for new lookups (default: %(default)s)")
    run.add_argument("--warn-after-days", "--stale-days", dest="warn_after_days", type=float,
                     default=DEFAULT_STALE_DAYS, metavar="DAYS",
                     help="warn when the plugin has written no heartbeat for this long, a sign it "
                          "stopped working (default: %(default)s)")

    config = {RENAMED_SETTINGS.get(key, key): value for key, value in load_config(known.config).items()}
    for key in ("books", "skip_books", "skip_languages", "bilingual_books"):
        if key in config and not isinstance(config[key], list):
            config[key] = [config[key]]
    try:
        if "etymology_sources" in config:
            config["etymology_sources"] = parse_etymology_sources(config["etymology_sources"])
        if isinstance(config.get("since"), str):
            config["since"] = parse_date(config["since"])
        elif hasattr(config.get("since"), "isoformat"):  # a TOML date
            config["since"] = parse_date(config["since"].isoformat())
    except argparse.ArgumentTypeError as exc:
        parser.error(f"{known.config}: {exc}")
    valid = {action.dest for action in parser._actions}
    unknown = sorted(set(config) - valid)
    if unknown:
        parser.error(f"unknown setting(s) in {known.config}: {', '.join(k.replace('_', '-') for k in unknown)}")
    for key in ("input", "state", "env_file"):
        if key in config:
            config[key] = Path(config[key]).expanduser()
    if "bilingual_books" in config:
        config["bilingual_books"] = [Path(p).expanduser() for p in config["bilingual_books"]]
    parser.set_defaults(**config)

    args = parser.parse_args(argv)
    args.bilingual_books = args.bilingual_books or []
    if args.skip_languages is None:
        args.skip_languages = [args.native_language]
    args.skip_languages = [lang for lang in args.skip_languages if lang.casefold() != "none"]
    if args.llm_provider == "compatible" and not args.llm_base_url:
        parser.error("--llm-provider compatible needs --llm-base-url")
    for action in parser._actions:  # values from the config file skip argparse's checks
        value = getattr(args, action.dest, None)
        if action.choices and value is not None and value not in action.choices:
            parser.error(f"{action.dest.replace('_', '-')} must be one of {', '.join(action.choices)}, not {value!r}")
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    conn = ensure_state_db(args.state)
    anki = AnkiConnect(args.anki_url)
    client = None
    if not args.no_llm:
        api_key = load_api_key(args.env_file, args.llm_provider)
        if not api_key and args.llm_provider != "compatible":
            names = " or ".join(API_KEY_NAMES[args.llm_provider])
            raise SystemExit(f"{names} not found in the environment or {args.env_file}")
        client = OpenAIClient(
            api_key or "",
            args.llm_model,
            (DictionaryEvidence(conn, [s for s in args.etymology_sources if s != "model"])
             if set(args.etymology_sources) - {"model"} else None),
            min_interval=args.llm_min_interval,
            max_retries=args.llm_max_retries,
            provider=args.llm_provider,
            native_language=args.native_language,
            base_url=args.llm_base_url,
            model_etymology="model" in args.etymology_sources,
        )
    importer = Importer(
        conn, anki, client, args.deck, args.note_type, args.skip_languages, args.fill_in_cards,
        BitextIndex(args.bilingual_books) if args.bilingual_books else None,
        RowFilter(args.since, args.books, args.skip_books),
        workers=args.workers,
    )
    watchdog = Watchdog(
        args.input.parent / HEARTBEAT_NAME, args.warn_after_days, args.state.parent / "status.json"
    )

    state = "starting"
    shape_ready = False
    done_signature = None
    while True:
        signature = input_signature(args.input)
        new_state = state
        if signature is None:
            new_state = f"waiting for {args.input}"
        elif (
            signature != done_signature
            or due_retries(conn)
            or importer.needs_rerun()
            or not state.startswith("ok")
        ):
            try:
                rows = read_rows(args.input)
                if not shape_ready:
                    ensure_anki_shape(anki, args.deck, args.note_type, args.fill_in_cards, args.front_hint)
                    shape_ready = True
                imported = importer.run(rows)
                if imported:
                    log(f"imported/updated {imported} note(s)")
                done_signature = signature
                new_state = "ok"
            except AnkiUnavailable as exc:
                new_state = f"Anki unavailable ({exc})"
            except AnkiEditorBusy:
                new_state = "waiting: close Anki's Browse or Edit window so notes can be updated"
                if state != new_state:
                    notify("vocabanki: waiting for Anki", "Close Anki's Browse or Edit window so cards can be updated.")
            except Exception as exc:  # keep the service alive; report what broke
                new_state = f"error: {type(exc).__name__}: {exc}"
        if new_state != state:
            log(new_state if new_state != "ok" else "Anki reachable, import up to date")
            state = new_state
            counts = dict(conn.execute(
                "SELECT coalesce(status, CASE WHEN last_error IS NULL THEN 'imported_before_v7' ELSE 'failed' END), "
                "count(*) FROM imported GROUP BY 1"
            ).fetchall())
            watchdog.write_status(
                state=state,
                input=str(args.input),
                rows_by_status=counts,
                pending_retries=conn.execute(
                    "SELECT count(*) FROM imported WHERE last_error IS NOT NULL"
                ).fetchone()[0],
            )
        watchdog.check()
        if args.once:
            return 0 if state == "ok" else 1
        time.sleep(args.interval)


def entry() -> None:
    """Console script entry point."""
    raise SystemExit(main(sys.argv[1:]))


if __name__ == "__main__":
    entry()
