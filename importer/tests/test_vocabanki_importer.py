import io
import sqlite3
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vocabanki_importer as IMPORTER  # noqa: E402


class EnrichmentTests(unittest.TestCase):
    def test_new_language_note_fields_are_normalized(self):
        result = IMPORTER.normalize_enrichment(
            {
                "source_language": "Spanish",
                "word_family": ["rapar", "rapado"],
                "word_family_meanings": "rapar — to crop; rapado — close-cropped",
                "etymology": "From rapar. ([dle.rae.es](https://dle.rae.es/rapar))",
                "text_correction": "cenado → pelado — required by context https://example.com/source",
            }
        )

        self.assertEqual(result["source_language"], "Spanish")
        self.assertEqual(result["word_family"], "rapar, rapado")
        self.assertIn("rapado", result["word_family_meanings"])
        self.assertEqual(result["etymology"], "From rapar.")
        self.assertIn("cenado", result["text_correction"])
        self.assertNotIn("http", result["text_correction"])

    def test_prompt_requires_conservative_corrections_and_family_glosses(self):
        prompt = IMPORTER.enrichment_prompt(
            {
                "word": "rape",
                "context": "el pelo cenado al rape",
                "book_title": "Novelas ejemplares",
            }
        )

        self.assertIn("word_family_meanings", prompt)
        self.assertIn("source_language", prompt)
        self.assertIn("target word's language", prompt)
        self.assertIn("never propose an exact replacement automatically", prompt)
        self.assertIn("Do not invent a person's gender", prompt)
        self.assertIn("appears verbatim", prompt)

    def test_no_search_prompt_and_policy_remove_unsupported_claims(self):
        prompt = IMPORTER.enrichment_prompt(
            {"word": "rape", "context": "el pelo cenado al rape"}
        )
        enrichment = IMPORTER.enforce_evidence_policy(
            {
                "etymology": "An unsupported origin.",
                "text_correction": "cenado → cortado",
            },
            has_dictionary_evidence=False,
        )

        self.assertIn("Set etymology to an empty string", prompt)
        self.assertIn("dictionary_lemma", prompt)
        self.assertEqual(enrichment["etymology"], "")
        self.assertEqual(enrichment["text_correction"], "")

    def test_search_policy_also_rejects_exact_text_corrections(self):
        enrichment = IMPORTER.enforce_evidence_policy(
            {
                "etymology": "Grounded origin.",
                "text_correction": "cenado → cortado",
            },
            has_dictionary_evidence=True,
        )

        self.assertEqual(enrichment["etymology"], "Grounded origin.")
        self.assertEqual(enrichment["text_correction"], "")

    def test_correction_policy_removes_speculative_alternatives(self):
        enrichment = IMPORTER.enforce_evidence_policy(
            {
                "etymology": "Grounded origin.",
                "text_correction": (
                    "suspected corruption: pelo cenado al rape — exact reading "
                    "uncertain; likely cortado or pelado"
                ),
            },
            has_dictionary_evidence=True,
        )

        self.assertEqual(
            enrichment["text_correction"],
            "suspected corruption: pelo cenado al rape — exact reading uncertain",
        )

    def test_note_fields_include_language_notes(self):
        fields = IMPORTER.note_fields(
            {"occurrence_id": "one", "word": "rape", "context": "al rape"},
            {
                "source_language": "Spanish",
                "word_family_meanings": "rapar — to crop",
                "etymology": "From rapar.",
                "text_correction": "cenado → pelado",
            },
            "test-model",
        )

        self.assertEqual(fields["SourceLanguage"], "Spanish")
        self.assertEqual(fields["WordFamilyMeanings"], "rapar — to crop")
        self.assertEqual(fields["Etymology"], "From rapar.")
        self.assertEqual(fields["TextCorrection"], "cenado → pelado")


class RateLimitTests(unittest.TestCase):
    def make_client(self):
        conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.addCleanup(conn.close)
        return IMPORTER.OpenAIClient(
            "key", "model", IMPORTER.DictionaryEvidence(conn)
        )

    def make_error(self, headers=None, body=b"{}"):
        error = urllib.error.HTTPError(
            "https://example.invalid",
            429,
            "Too Many Requests",
            headers or {},
            io.BytesIO(body),
        )
        self.addCleanup(error.close)
        return error

    def test_retry_after_header_is_honored(self):
        client = self.make_client()
        error = self.make_error({"Retry-After": "90"})

        self.assertEqual(client._rate_limit_delay(error, 1), 90.0)

    def test_retry_after_milliseconds_is_honored(self):
        client = self.make_client()
        error = self.make_error({"retry-after-ms": "45000"})

        self.assertEqual(client._rate_limit_delay(error, 1), 45.0)

    def test_exponential_delay_is_bounded(self):
        client = self.make_client()

        self.assertEqual(
            client._rate_limit_delay(self.make_error(), 10),
            IMPORTER.RATE_LIMIT_MAX_DELAY,
        )


class DictionaryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.dictionary = IMPORTER.DictionaryEvidence(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_spanish_evidence_keeps_homonyms_and_parent(self):
        evidence, parents = self.dictionary._spanish_evidence(
            {
                "data": {
                    "meanings": [
                        {
                            "origin": {"raw": "De rapar."},
                            "senses": [{"description": "Corte de pelo"}],
                            "locutions": [
                                {
                                    "expression": "al rape",
                                    "senses": [
                                        {"description": "A la raíz del cabello"}
                                    ],
                                }
                            ],
                        },
                        {
                            "origin": {"raw": "Del cat. rap."},
                            "senses": [{"description": "pejesapo"}],
                        },
                    ]
                }
            }
        )

        self.assertEqual(parents, ["rapar"])
        self.assertIn("expression al rape", evidence)
        self.assertIn("homonym 2", evidence)

    def test_french_entry_resolves_inflection_and_extracts_etymology(self):
        responses = {
            "search/perp%C3%A9traient": [
                {"form": "perpétrer", "pos": "verbe", "label": "perpétrer"}
            ],
            "word/perp%C3%A9trer/verbe": {
                "content": [
                    {
                        "id": "etymology",
                        "content": [
                            "<div>Empr. au lat. <i>perpetrare</i> « accomplir ».</div>"
                        ],
                    }
                ]
            },
        }

        def fake_get(url):
            key = url.split("/api/", 1)[1]
            return responses[key]

        self.dictionary._get_json = fake_get
        evidence = self.dictionary._french("perpétraient", "verb")

        self.assertEqual(evidence, "Empr. au lat. perpetrare « accomplir ».")

    def test_rate_limited_dictionary_is_retried(self):
        attempts = []
        body = b'{"ok": true}'

        def fake_urlopen(request, timeout):
            attempts.append(request.full_url)
            if len(attempts) < 3:
                raise urllib.error.HTTPError(request.full_url, 429, "Too Many", {}, io.BytesIO(b""))
            return io.BytesIO(body)

        original_open, original_sleep = IMPORTER.urllib.request.urlopen, IMPORTER.time.sleep
        IMPORTER.urllib.request.urlopen = fake_urlopen
        IMPORTER.time.sleep = lambda seconds: None
        self.addCleanup(setattr, IMPORTER.urllib.request, "urlopen", original_open)
        self.addCleanup(setattr, IMPORTER.time, "sleep", original_sleep)
        self.assertEqual(IMPORTER.DictionaryEvidence._get_json("https://example.invalid/x"), {"ok": True})
        self.assertEqual(len(attempts), 3)

    def test_missing_word_and_unavailable_site(self):
        codes = []

        def fake_urlopen(request, timeout):
            raise urllib.error.HTTPError(request.full_url, codes[0], "x", {}, io.BytesIO(b""))

        original_open, original_sleep = IMPORTER.urllib.request.urlopen, IMPORTER.time.sleep
        IMPORTER.urllib.request.urlopen = fake_urlopen
        IMPORTER.time.sleep = lambda seconds: None
        self.addCleanup(setattr, IMPORTER.urllib.request, "urlopen", original_open)
        self.addCleanup(setattr, IMPORTER.time, "sleep", original_sleep)
        codes[:] = [404]
        self.assertIsNone(IMPORTER.DictionaryEvidence._get_json("https://example.invalid/a"))
        codes[:] = [429]
        with self.assertRaises(IMPORTER.DictionaryUnavailable):
            IMPORTER.DictionaryEvidence._get_json("https://example.invalid/b")

    def test_requests_to_one_site_are_spaced_out(self):
        slept = []
        original_sleep = IMPORTER.time.sleep
        IMPORTER.time.sleep = slept.append
        self.addCleanup(setattr, IMPORTER.time, "sleep", original_sleep)
        IMPORTER.DictionaryEvidence._next_at.clear()
        for _ in range(3):
            IMPORTER.DictionaryEvidence._pace("https://slow.example/x")
        IMPORTER.DictionaryEvidence._pace("https://other.example/x")
        self.assertEqual(len(slept), 2)  # the 2nd and 3rd request to slow.example wait
        self.assertGreater(slept[1], slept[0])

    def test_any_language_falls_back_to_wiktionary(self):
        calls = []

        def fake_kaikki(edition, language, lemma):
            calls.append((edition, language, lemma))
            return {"dictionary": ["From fern + Weh."], "dewiktionary": ["Zusammensetzung aus fern und Weh."]}[edition]

        self.dictionary._kaikki = fake_kaikki
        evidence = self.dictionary.lookup("German", "Fernweh", "noun")
        self.assertIn("English Wiktionary:\nFrom fern + Weh.", evidence)
        self.assertIn("Deutsch Wiktionary:\nZusammensetzung", evidence)
        self.assertEqual([c[0] for c in calls], ["dictionary", "dewiktionary"])
        self.assertEqual(self.dictionary.lookup("uncertain", "x", ""), "")

    def test_spanish_site_over_quota_falls_back_to_wiktionary(self):
        def over_quota(lemma):
            raise IMPORTER.DictionaryUnavailable("rae-api.com: HTTP 429, quota")

        self.dictionary._spanish = over_quota
        self.dictionary._kaikki = lambda edition, language, lemma: (
            ["Compuesto de mal y parir."] if edition == "eswiktionary" else [])
        self.assertEqual(self.dictionary.lookup("Spanish", "malparir", "verb"),
                         "Español Wiktionary:\nCompuesto de mal y parir.")

    def test_every_source_unavailable_raises(self):
        def down(*args):
            raise IMPORTER.DictionaryUnavailable("down")

        self.dictionary._spanish = down
        self.dictionary._kaikki = down
        with self.assertRaises(IMPORTER.DictionaryUnavailable):
            self.dictionary.lookup("Spanish", "gozne", "noun")

    def test_etymology_tree_is_stripped(self):
        text = "Etymology tree\nLatin mora\nLatin dēmorārīder.\nSpanish demorar\nDerived from Latin dēmorārī."
        self.assertEqual(IMPORTER.DictionaryEvidence._strip_etymology_tree(text, "Spanish", "demorar"),
                         "Derived from Latin dēmorārī.")
        self.assertEqual(IMPORTER.DictionaryEvidence._strip_etymology_tree("From azor + -ar.", "Spanish", "azorar"),
                         "From azor + -ar.")



class FakeAnki:
    """In-memory stand-in for the AnkiConnect actions the importer uses."""

    def __init__(self):
        self.notes = {}
        self.suspended = set()
        self.next_id = 1000
        self.models = {}
        self.calls = []

    def call(self, action, **params):
        self.calls.append(action)
        handler = getattr(self, "do_" + action)
        return handler(**params)

    def do_deckNames(self):
        return ["KOReader Vocab"]

    def do_modelNames(self):
        return list(self.models)

    def do_createModel(self, modelName, inOrderFields, css, cardTemplates):
        self.models[modelName] = {"fields": list(inOrderFields), "templates": [t["Name"] for t in cardTemplates]}

    def do_modelFieldNames(self, modelName):
        return self.models[modelName]["fields"]

    def do_modelFieldAdd(self, modelName, fieldName):
        self.models[modelName]["fields"].append(fieldName)

    def do_modelTemplates(self, modelName):
        return {name: {} for name in self.models[modelName]["templates"]}

    def do_modelTemplateAdd(self, modelName, template):
        self.models[modelName]["templates"].append(template["Name"])

    def do_updateModelTemplates(self, model):
        pass

    def do_updateModelStyling(self, model):
        pass

    def do_findNotes(self, query):
        wanted = query.strip('"').split(":", 1)[1]
        return [nid for nid, n in self.notes.items() if n["fields"]["OccurrenceId"] == wanted]

    def do_notesInfo(self, notes):
        out = []
        for nid in notes:
            note = self.notes.get(nid)
            if note is None:
                out.append({})
            else:
                out.append({
                    "noteId": nid,
                    "tags": list(note["tags"]),
                    "fields": {k: {"value": v, "order": 0} for k, v in note["fields"].items()},
                })
        return out

    def do_addNote(self, note):
        self.next_id += 1
        fields = {name: "" for name in IMPORTER.FIELDS}
        fields.update(note["fields"])
        self.notes[self.next_id] = {"fields": fields, "tags": set(note["tags"])}
        return self.next_id

    def do_updateNoteFields(self, note):
        self.notes[note["id"]]["fields"].update(note["fields"])

    def do_addTags(self, notes, tags):
        for nid in notes:
            self.notes[nid]["tags"].update(tags.split())

    def do_removeTags(self, notes, tags):
        for nid in notes:
            self.notes[nid]["tags"].difference_update(tags.split())

    def do_findCards(self, query):
        return [int(query.split(":", 1)[1])]

    def do_suspend(self, cards):
        self.suspended.update(cards)

    def do_unsuspend(self, cards):
        self.suspended.difference_update(cards)


class FakeClient:
    model = "fake-model"
    cache_model = "fake-model"

    def __init__(self, lemmas=None, language="Spanish", fail=False):
        self.lemmas = lemmas or {}
        self.language = language
        self.fail = fail
        self.calls = 0

    def enrich(self, row):
        self.calls += 1
        if self.fail:
            raise RuntimeError("model exploded")
        word = row["word"]
        return IMPORTER.normalize_enrichment({
            "source_language": self.language,
            "gloss": f"gloss of {word}",
            "definition": f"<{word}> in context",
            "dictionary_lemma": self.lemmas.get(word, word),
            "dictionary_pos": "verb",
        })


def make_row(occurrence_id, word, context, created_at="100", book="Don Quijote de la Mancha"):
    return IMPORTER.clean_row({
        "occurrence_id": occurrence_id,
        "word": word,
        "highlight": "",
        "context": context,
        "book_title": book,
        "context_mode": "sentence",
        "created_at": created_at,
    })


class RowCleaningTests(unittest.TestCase):
    def test_int64_suffix_and_decorations_are_removed(self):
        row = IMPORTER.clean_row({
            "occurrence_id": "a", "word": "ronquido",
            "context": "↔<br>  El perro duerme con un suave ronquido.<br>* * *",
            "created_at": "1786508152LL", "updated_at": "1786508152LL",
        })
        self.assertEqual(row["created_at"], "1786508152")
        self.assertEqual(row["updated_at"], "1786508152")
        self.assertEqual(row["context"], "El perro duerme con un suave ronquido.")

    def test_symbols_at_line_ends_are_trimmed(self):
        self.assertEqual(
            IMPORTER.clean_context("comentó: ↔<br>–Tal como están las cosas"),
            "comentó:<br>–Tal como están las cosas",
        )

    def test_short_real_lines_are_kept(self):
        self.assertEqual(IMPORTER.clean_context("—Sí.<br>Dijo"), "—Sí.<br>Dijo")

    def test_context_html_escapes_and_bolds_case_insensitively(self):
        row = {"word": "sube", "context": "Sube <despacio> & calla.<br>Más"}
        self.assertEqual(
            IMPORTER.context_html(row),
            "<b>Sube</b> &lt;despacio&gt; &amp; calla.<br>Más",
        )
        self.assertEqual(
            IMPORTER.context_blank(row),
            "<b>[…]</b> &lt;despacio&gt; &amp; calla.<br>Más",
        )

    def test_llm_text_is_escaped_in_fields(self):
        fields = IMPORTER.note_fields(
            {"occurrence_id": "a", "word": "x", "context": "x"},
            {"definition": "a <b>bold</b> claim"},
            "m",
        )
        self.assertEqual(fields["Definition"], "a &lt;b&gt;bold&lt;/b&gt; claim")

    def test_tags_name_language_and_book(self):
        tags = IMPORTER.note_tags({"book_title": "Novelas ejemplares"}, {"source_language": "Spanish"})
        self.assertEqual(tags, ["koreader_vocab", "lang::spanish", "book::novelas_ejemplares"])


class ImporterFlowTests(unittest.TestCase):
    def setUp(self):
        self.conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.anki = FakeAnki()
        IMPORTER.ensure_anki_shape(self.anki, "KOReader Vocab", "KOReader Vocab")
        self.logs = []
        self._log = IMPORTER.log
        IMPORTER.log = self.logs.append

    def tearDown(self):
        IMPORTER.log = self._log
        self.conn.close()

    def importer(self, client, **kwargs):
        return IMPORTER.Importer(self.conn, self.anki, client, "KOReader Vocab", "KOReader Vocab", **kwargs)

    def test_each_lookup_of_a_lemma_gets_its_own_note_and_a_count(self):
        client = FakeClient(lemmas={"demorando": "demorar", "demoró": "demorar"})
        rows = [
            make_row("a", "demorando", "Camina, demorando la vuelta.", "100"),
            make_row("b", "demoró", "Se demoró en la puerta.", "200", book="Otro libro"),
            make_row("c", "ronquido", "un suave ronquido", "300"),
        ]
        self.assertEqual(self.importer(client).run(rows), 3)

        notes = {n["fields"]["Word"]: n["fields"] for n in self.anki.notes.values()}
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes["demorando"]["Lemma"], "demorar")
        self.assertTrue(notes["demorando"]["LookupInfo"].startswith("Looked up 2 times · this is #1"))
        self.assertTrue(notes["demoró"]["LookupInfo"].startswith("Looked up 2 times · this is #2"))
        self.assertEqual(notes["ronquido"]["LookupInfo"], "")
        self.assertEqual(notes["demorando"]["Definition"], "&lt;demorando&gt; in context")

    def test_a_later_lookup_updates_the_count_on_earlier_notes(self):
        client = FakeClient(lemmas={"demorando": "demorar", "demoró": "demorar"})
        first = [make_row("a", "demorando", "Camina, demorando la vuelta.", "100")]
        self.importer(client).run(first)
        self.importer(client).run(first + [make_row("b", "demoró", "Se demoró en la puerta.", "200")])
        notes = {n["fields"]["Word"]: n["fields"] for n in self.anki.notes.values()}
        self.assertTrue(notes["demorando"]["LookupInfo"].startswith("Looked up 2 times · this is #1"))

    def test_filters_leave_rows_out_without_retiring_their_notes(self):
        rows = [make_row("a", "hidalgo", "un hidalgo", "100", book="Don Quijote de la Mancha"),
                make_row("b", "galgo", "un galgo", "200", book="Novelas ejemplares")]
        self.assertEqual(self.importer(FakeClient()).run(rows), 2)
        later = self.importer(FakeClient())
        later.row_filter = IMPORTER.RowFilter(books=["quijote"])
        later.run(rows + [make_row("c", "rocín", "un rocín", "300", book="Novelas ejemplares")])
        words = sorted(n["fields"]["Word"] for n in self.anki.notes.values())
        self.assertEqual(words, ["galgo", "hidalgo"])  # "rocín" filtered out, "galgo" kept
        self.assertFalse(any(IMPORTER.REMOVED_TAG in n["tags"] for n in self.anki.notes.values()))

    def test_row_filter_by_date_and_book(self):
        keep = IMPORTER.RowFilter(since=150, skip_books=["ejemplares"])
        self.assertFalse(keep.wants({"created_at": "100", "book_title": "Don Quijote"}))
        self.assertTrue(keep.wants({"created_at": "200", "book_title": "Don Quijote"}))
        self.assertFalse(keep.wants({"created_at": "200", "book_title": "Novelas ejemplares"}))
        self.assertTrue(IMPORTER.RowFilter().wants({}))

    def test_model_etymology_only_without_dictionary_evidence(self):
        class Dictionary:
            conn = None

            def __init__(self, evidence):
                self.evidence = evidence

            def lookup(self, language, lemma, pos):
                return self.evidence

        def client(mode, evidence):
            c = IMPORTER.OpenAIClient("key", "gpt-6-luna", None if mode == "off" else Dictionary(evidence),
                                      min_interval=0, provider="openrouter", model_etymology=mode == "model")
            prompts = []

            def fake(prompt, fields, occurrence_id, kind):
                prompts.append(kind)
                if kind == "etymology":
                    return {"etymology": "From Latin “ex”." if "No dictionary entry" in prompt else "Per the entry."}
                return {f: "" for f in fields} | {"source_language": "Italian", "gloss": "x",
                                                  "dictionary_lemma": "parola"}
            c._request_json = fake
            return c, prompts

        row = {"occurrence_id": "a", "word": "parola", "context": "una parola"}
        c, prompts = client("model", "")
        out = c.enrich(row)
        self.assertEqual((out["etymology"], out["etymology_unverified"]), ("From Latin “ex”.", "1"))
        self.assertEqual(IMPORTER.note_fields(row, out, "m")["EtymologyNote"], "unverified")
        c, _ = client("model", "entry text")  # a dictionary entry wins, not marked
        out = c.enrich(row)
        self.assertEqual(out["etymology"], "Per the entry.")
        self.assertFalse(out.get("etymology_unverified"))
        c, _ = client("dictionary", "")
        self.assertEqual(c.enrich(row)["etymology"], "")
        c, prompts = client("off", "entry text")
        self.assertEqual(c.enrich(row)["etymology"], "")
        self.assertEqual(prompts, ["card"])

    def test_etymology_sources_choose_and_order_lookups(self):
        dictionary = IMPORTER.DictionaryEvidence(self.conn, ["wiktionary"])
        dictionary._spanish = lambda lemma: self.fail("rae was left out")
        dictionary._kaikki = lambda edition, language, lemma: ["De mal y parir."] if edition == "eswiktionary" else []
        self.assertEqual(dictionary.lookup("Spanish", "malparir", "verb"), "Español Wiktionary:\nDe mal y parir.")

    def test_parallel_enrichment_imports_every_row_once(self):
        import threading
        seen_threads = set()

        class ThreadedClient(FakeClient):
            def enrich(self, row):
                seen_threads.add(threading.get_ident())
                if row["word"] == "palabra5":
                    raise RuntimeError("model exploded")
                return super().enrich(row)

        client = ThreadedClient()
        importer = self.importer(client)
        importer.workers = 4
        rows = [make_row(f"r{i}", f"palabra{i}", f"una palabra{i} aquí", str(100 + i)) for i in range(10)]
        self.assertEqual(importer.run(rows), 9)
        self.assertEqual(len(self.anki.notes), 9)
        self.assertGreater(len(seen_threads), 1)
        failed = self.conn.execute("SELECT occurrence_id FROM imported WHERE last_error IS NOT NULL").fetchall()
        self.assertEqual(failed, [("r5",)])
        self.assertEqual(importer.prefetched, {})

    def test_busy_anki_editor_does_not_count_against_the_row(self):
        importer = self.importer(FakeClient())
        original = self.anki.call

        def busy(action, **params):
            if action == "addNote":
                raise IMPORTER.AnkiEditorBusy("addNote: Close the affected editor")
            return original(action, **params)

        self.anki.call = busy
        row = make_row("a", "ronquido", "un suave ronquido", "100")
        with self.assertRaises(IMPORTER.AnkiEditorBusy):
            importer.run([row])
        self.assertIsNone(importer.conn.execute(
            "SELECT last_error FROM imported WHERE occurrence_id = 'a'").fetchone())
        self.anki.call = original
        self.assertEqual(importer.run([make_row("a", "ronquido", "un suave ronquido", "100")]), 1)

    def test_identical_lookups_share_enrichment_and_note(self):
        client = FakeClient()
        rows = [
            make_row("a", "atraído", "había atraído una nube de moscas", "100"),
            make_row("b", "atraído", "había atraído una nube de moscas", "200"),
        ]
        self.importer(client).run(rows)
        self.assertEqual(client.calls, 1)
        self.assertEqual(len(self.anki.notes), 1)
        # The repeat still counts as a lookup.
        self.assertTrue(next(iter(self.anki.notes.values()))["fields"]["LookupInfo"].startswith("Looked up 2 times"))

    def test_rerun_without_changes_does_nothing(self):
        client = FakeClient()
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(client).run(rows)
        self.anki.calls.clear()
        self.assertEqual(self.importer(client).run(rows), 0)
        self.assertNotIn("updateNoteFields", self.anki.calls)
        self.assertNotIn("addNote", self.anki.calls)

    def test_fields_edited_in_anki_are_kept(self):
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(FakeClient()).run(rows)
        note_id, note = next(iter(self.anki.notes.items()))
        note["fields"]["Gloss"] = "snore (my wording)"

        rows = [make_row("a", "ronquido", "un suave ronquido.", "100")]  # content changed
        self.importer(FakeClient()).run(rows)

        self.assertEqual(note["fields"]["Gloss"], "snore (my wording)")
        self.assertIn("ronquido.", note["fields"]["Context"])
        self.assertTrue(any("kept edited field(s) Gloss" in line for line in self.logs))

    def test_notes_tagged_edited_are_not_touched(self):
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(FakeClient()).run(rows)
        note = next(iter(self.anki.notes.values()))
        note["tags"].add("edited")
        self.importer(FakeClient()).run([make_row("a", "ronquido", "otro contexto ronquido", "100")])
        self.assertEqual(note["fields"]["Context"], "un suave ronquido")

    def test_skipped_language_retires_existing_note(self):
        rows = [make_row("a", "snapped", "the branch snapped", "100")]
        self.importer(FakeClient(language="English"), skip_languages=[]).run(rows)
        note_id = next(iter(self.anki.notes))

        self.conn.execute("UPDATE imported SET row_checksum = 'old'")
        self.importer(FakeClient(language="English"), skip_languages=["English"]).run(rows)
        self.assertIn(note_id, self.anki.suspended)
        self.assertIn(IMPORTER.SKIPPED_TAG, self.anki.notes[note_id]["tags"])

    def test_deleted_on_kobo_is_suspended_and_restored(self):
        client = FakeClient()
        keep = [make_row(str(i), f"palabra{i}", f"una palabra{i}", str(100 + i)) for i in range(3)]
        gone = make_row("x", "ronquido", "un suave ronquido", "50")
        self.importer(client).run(keep + [gone])
        gone_note = next(n for n, v in self.anki.notes.items() if v["fields"]["Word"] == "ronquido")

        self.importer(client).run(keep)
        self.assertIn(gone_note, self.anki.suspended)

        self.importer(client).run(keep + [gone])
        self.assertNotIn(gone_note, self.anki.suspended)
        self.assertNotIn(IMPORTER.REMOVED_TAG, self.anki.notes[gone_note]["tags"])

    def test_truncated_file_does_not_suspend_the_deck(self):
        client = FakeClient()
        rows = [make_row(str(i), f"palabra{i}", f"una palabra{i}", str(100 + i)) for i in range(4)]
        self.importer(client).run(rows)
        self.importer(client).run(rows[:1])
        self.assertEqual(self.anki.suspended, set())

    def test_note_deleted_in_anki_is_not_recreated(self):
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(FakeClient()).run(rows)
        self.anki.notes.clear()
        self.conn.execute("UPDATE imported SET row_checksum = 'old'")
        self.importer(FakeClient()).run(rows)
        self.assertEqual(self.anki.notes, {})

    def test_failed_rows_back_off(self):
        client = FakeClient(fail=True)
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(client).run(rows)
        self.importer(client).run(rows)
        self.assertEqual(client.calls, 1)
        attempts, next_retry = self.conn.execute(
            "SELECT attempts, next_retry_at FROM imported"
        ).fetchone()
        self.assertEqual(attempts, 1)
        self.assertGreater(next_retry, IMPORTER.time.time() + 30)

    def test_exhausted_credit_pauses_without_penalizing_rows(self):
        class BrokeClient(FakeClient):
            def enrich(self, row):
                self.calls += 1
                raise IMPORTER.LLMQuotaExhausted("no credit")

        notified = []
        original = IMPORTER.notify
        IMPORTER.notify = lambda summary, body: notified.append(summary)
        self.addCleanup(setattr, IMPORTER, "notify", original)
        client = BrokeClient()
        importer = self.importer(client)
        rows = [make_row(str(i), f"palabra{i}", f"una palabra{i}", str(100 + i)) for i in range(3)]
        importer.run(rows)
        importer.run(rows)
        self.assertEqual(client.calls, 1)  # stopped at the first row, then paused
        self.assertEqual(len(notified), 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM imported").fetchone()[0], 0)
        self.assertFalse(importer.needs_rerun())
        importer.llm_paused_until = 1.0
        self.assertTrue(importer.needs_rerun())

    def test_quota_error_body_is_recognized(self):
        conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.addCleanup(conn.close)
        client = IMPORTER.OpenAIClient("key", "model", IMPORTER.DictionaryEvidence(conn), min_interval=0)
        body = b'{"error": {"type": "insufficient_quota", "code": "credit_balance_exhausted"}}'

        def fake_urlopen(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, io.BytesIO(body))

        original = IMPORTER.urllib.request.urlopen
        IMPORTER.urllib.request.urlopen = fake_urlopen
        self.addCleanup(setattr, IMPORTER.urllib.request, "urlopen", original)
        with self.assertRaises(IMPORTER.LLMQuotaExhausted):
            client._request_json("prompt", ["gloss"], "a", "card")

    def test_production_cards_add_template_and_flag(self):
        IMPORTER.ensure_anki_shape(self.anki, "KOReader Vocab", "KOReader Vocab", production=True)
        self.assertIn("Fill in the word", self.anki.models["KOReader Vocab"]["templates"])
        rows = [make_row("a", "ronquido", "un suave ronquido", "100")]
        self.importer(FakeClient(), production=True).run(rows)
        note = next(iter(self.anki.notes.values()))
        self.assertEqual(note["fields"]["Production"], "y")
        self.assertEqual(note["fields"]["ContextBlank"], "un suave <b>[…]</b>")

    def test_anki_unavailable_stops_the_pass(self):
        class DownAnki(FakeAnki):
            def call(self, action, **params):
                raise IMPORTER.AnkiUnavailable("refused")

        importer = IMPORTER.Importer(self.conn, DownAnki(), FakeClient(), "d", "m")
        with self.assertRaises(IMPORTER.AnkiUnavailable):
            importer.run([make_row("a", "ronquido", "un suave ronquido", "100")])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM imported").fetchone()[0], 0)


NO_CONFIG = ["--config", "/nonexistent/vocabanki.toml"]


def args(*argv):
    """Parse options without reading the user's own config file."""
    return IMPORTER.parse_args(NO_CONFIG + list(argv))


class ArgsTests(unittest.TestCase):
    def test_skip_languages_default_to_the_native_language(self):
        self.assertEqual(args().skip_languages, ["English"])
        self.assertEqual(args("--native-language", "German").skip_languages, ["German"])
        self.assertEqual(args("--skip-language", "none").skip_languages, [])

    def test_config_file_sets_defaults_and_options_win(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text('llm-provider = "openrouter"\nllm_model = "x/y"\ninput = "~/k.tsv"\n'
                              'bitext = ["~/books"]\nskip-language = ["English", "German"]\n')
            parsed = IMPORTER.parse_args(["--config", str(config), "--llm-model", "z"])
            self.assertEqual(parsed.llm_provider, "openrouter")
            self.assertEqual(parsed.llm_model, "z")
            self.assertEqual(parsed.input, Path.home() / "k.tsv")
            self.assertEqual(parsed.bilingual_books, [Path.home() / "books"])
            self.assertEqual(parsed.skip_languages, ["English", "German"])
            config.write_text('no-such-option = 1\n')
            with self.assertRaises(SystemExit):
                IMPORTER.parse_args(["--config", str(config)])

    def test_old_option_names_still_work(self):
        import tempfile
        parsed = args("--model", "Mi tipo", "--no-enrich", "--production-cards", "--stale-days", "9",
                      "--bitext", "/tmp/b.epub")
        self.assertEqual((parsed.note_type, parsed.no_llm, parsed.fill_in_cards, parsed.warn_after_days),
                         ("Mi tipo", True, True, 9.0))
        self.assertEqual(parsed.bilingual_books, [Path("/tmp/b.epub")])
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "c.toml"
            config.write_text('model = "Old"\nproduction-cards = true\nbitext = ["~/x.epub"]\nskip-language = "German"\n')
            parsed = IMPORTER.parse_args(["--config", str(config)])
            self.assertEqual((parsed.note_type, parsed.fill_in_cards, parsed.skip_languages),
                             ("Old", True, ["German"]))
            self.assertEqual(parsed.bilingual_books, [Path.home() / "x.epub"])

    def test_filter_options_and_config(self):
        import tempfile
        parsed = args("--since", "2026-12-01", "--book", "Quijote", "--skip-book", "Novelas")
        self.assertEqual(parsed.since, IMPORTER.parse_date("2026-12-01"))
        self.assertEqual((parsed.books, parsed.skip_books), (["Quijote"], ["Novelas"]))
        with self.assertRaises(SystemExit):
            args("--since", "1 December")
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "c.toml"
            config.write_text('since = 2026-12-01\nbook = "Quijote"\n')
            parsed = IMPORTER.parse_args(["--config", str(config)])
            self.assertEqual((parsed.since, parsed.books), (IMPORTER.parse_date("2026-12-01"), ["Quijote"]))

    def test_etymology_option(self):
        import tempfile
        self.assertEqual(args().etymology_sources, ["rae", "portail-lexical", "wiktionary"])
        self.assertEqual(args("--etymology-sources", "wiktionary,model").etymology_sources, ["wiktionary", "model"])
        self.assertEqual(args("--etymology-sources", "none").etymology_sources, [])
        with self.assertRaises(SystemExit):
            args("--etymology-sources", "wiktionary,guess")
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "c.toml"
            config.write_text('etymology-sources = ["Wiktionary", "model"]\n')
            self.assertEqual(IMPORTER.parse_args(["--config", str(config)]).etymology_sources, ["wiktionary", "model"])
            config.write_text('etymology-sources = ["guess"]\n')
            with self.assertRaises((SystemExit, IMPORTER.argparse.ArgumentTypeError)):
                IMPORTER.parse_args(["--config", str(config)])

    def test_compatible_provider_needs_a_base_url(self):
        with self.assertRaises(SystemExit):
            args("--llm-provider", "compatible")
        self.assertEqual(args("--llm-provider", "compatible", "--llm-base-url", "http://h/v1").llm_base_url,
                         "http://h/v1")


class ProviderTests(unittest.TestCase):
    def test_compatible_endpoint_gets_chat_completions_without_a_key(self):
        client = IMPORTER.OpenAIClient("", "local-model", None, 0, 0, provider="compatible",
                                       base_url="http://localhost:11434/v1/")
        seen = {}

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout):
            seen["url"], seen["auth"] = request.full_url, request.get_header("Authorization")
            seen["body"] = __import__("json").loads(request.data)
            body = {"choices": [{"message": {"content": '{"etymology": "x"}'}}]}
            return Response(__import__("json").dumps(body).encode())

        original = IMPORTER.urllib.request.urlopen
        IMPORTER.urllib.request.urlopen = fake_urlopen
        try:
            self.assertEqual(client._request_json("p", ["etymology"], "id", "test"), {"etymology": "x"})
        finally:
            IMPORTER.urllib.request.urlopen = original
        self.assertEqual(seen["url"], "http://localhost:11434/v1/chat/completions")
        self.assertIsNone(seen["auth"])
        self.assertEqual(seen["body"]["model"], "local-model")

    def test_cards_are_written_in_the_native_language(self):
        prompt = IMPORTER.enrichment_prompt({"word": "x", "context": "x"}, "German")
        self.assertIn("written in German", prompt)
        self.assertIn("natural German translation", prompt)
        self.assertIn("German etymology", IMPORTER.etymology_prompt({}, {}, "evidence", "German"))
        client = IMPORTER.OpenAIClient("k", "m", None, native_language="German")
        self.assertEqual(client.cache_model, "m|German")
        self.assertEqual(IMPORTER.OpenAIClient("k", "m", None).cache_model, "m")

    def test_old_state_files_get_the_renamed_column(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE enrichment (occurrence_id TEXT PRIMARY KEY, row_checksum TEXT, "
                     "enrichment_version TEXT, gemini_model TEXT NOT NULL, payload_json TEXT, "
                     "enriched_at INTEGER, last_error TEXT)")
        conn.commit()
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.sqlite3"
            old = sqlite3.connect(path)
            old.execute("CREATE TABLE enrichment (occurrence_id TEXT PRIMARY KEY, row_checksum TEXT, "
                        "enrichment_version TEXT, gemini_model TEXT NOT NULL, payload_json TEXT, "
                        "enriched_at INTEGER, last_error TEXT)")
            old.commit()
            old.close()
            columns = [r[1] for r in IMPORTER.ensure_state_db(path).execute("PRAGMA table_info(enrichment)")]
            self.assertIn("llm_model", columns)
            self.assertNotIn("gemini_model", columns)



def write_bitext_epub(path, spans=False, machine=False):
    """A minimal EPUB in the bitextual footnotes format (machine: as made by
    bitextual-epub --translate)."""
    import zipfile
    ref = '<a href="ch.notes.xhtml#n{0}" class="bitextual-note-ref" epub:type="noteref">↔</a>'
    if spans:
        body = (f'<p><span>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. {ref.format(1)}</span><br/><br/>'
                f'<span>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. {ref.format(2)}</span></p>')
    else:
        body = (f'<p>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. {ref.format(1)}</p>'
                f'<p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. {ref.format(2)}</p>')
    notes = ('<aside id="n1" epub:type="footnote"><p>In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing.</p>'
             '<a href="#">Back</a></aside>'
             '<aside id="n2" epub:type="footnote"><p>He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.</p></aside>')
    if machine:
        notes = notes.replace('epub:type="footnote"', 'epub:type="footnote" class="bitextual-translation-note bitextual-machine-translation"')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("OEBPS/content.opf", "<package><metadata><dc:title>Don Quijote de la Mancha</dc:title></metadata></package>")
        z.writestr("OEBPS/Text/ch.xhtml", f"<html><body>{body}</body></html>")
        z.writestr("OEBPS/Text/ch.notes.xhtml", f"<html><body>{notes}</body></html>")


class BitextTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.dir)

    def test_paragraph_and_span_layouts_are_both_read(self):
        for spans in (False, True):
            path = self.dir / f"pp-{spans}.epub"
            write_bitext_epub(path, spans)
            index = IMPORTER.BitextIndex([path])
            index.refresh()
            source, english = index.lookup(
                "Don Quijote de la Mancha", "↔<br>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor.", "astillero"
            )
            self.assertEqual(english, "In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing.")
            self.assertEqual(source, "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor.")
            self.assertIn("housekeeper past forty", index.lookup("Other title", "así ensillaba el rocín como tomaba la podadera", "podadera")[1])
            self.assertEqual(index.lookup("Don Quijote de la Mancha", "¿Rezando?", "Rezando"), ("", ""))

    def test_reference_reaches_prompt_and_card(self):
        path = self.dir / "pp.epub"
        write_bitext_epub(path)
        conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.addCleanup(conn.close)
        anki = FakeAnki()
        IMPORTER.ensure_anki_shape(anki, "KOReader Vocab", "KOReader Vocab")
        prompts = []

        class SpyClient(FakeClient):
            def enrich(self, row):
                prompts.append(IMPORTER.enrichment_prompt(row))
                return super().enrich(row)

        importer = IMPORTER.Importer(conn, anki, SpyClient(), "KOReader Vocab", "KOReader Vocab",
                                     bitext=IMPORTER.BitextIndex([self.dir]))
        importer.run([make_row("a", "astillero", "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor.")])
        self.assertIn("Reference translation", prompts[0])
        self.assertIn("a lean hack, and a greyhound for coursing", prompts[0])
        note = next(iter(anki.notes.values()))
        self.assertIn("a lean hack, and a greyhound for coursing", note["fields"]["PublishedTranslation"])
        self.assertIn("<mark>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en <b>astillero</b>, adarga antigua, rocín flaco y galgo corredor.</mark>",
                      note["fields"]["PublishedSource"])

    def test_machine_made_book_translation_is_labelled(self):
        path = self.dir / "mt.epub"
        write_bitext_epub(path, machine=True)
        conn = IMPORTER.ensure_state_db(Path(":memory:"))
        self.addCleanup(conn.close)
        anki = FakeAnki()
        IMPORTER.ensure_anki_shape(anki, "KOReader Vocab", "KOReader Vocab")
        prompts = []

        class SpyClient(FakeClient):
            def enrich(self, row):
                prompts.append(IMPORTER.enrichment_prompt(row))
                return super().enrich(row)

        bitext = IMPORTER.BitextIndex([path])
        importer = IMPORTER.Importer(conn, anki, SpyClient(), "KOReader Vocab", "KOReader Vocab", bitext=bitext)
        context = "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor."
        importer.run([make_row("a", "astillero", context)])
        self.assertIn("machine-made", prompts[0])
        note = next(iter(anki.notes.values()))
        self.assertEqual(note["fields"]["MachineTranslation"], "y")
        self.assertIn("a lean hack", note["fields"]["PublishedTranslation"])
        # the book's own data is left as it was for the next lookup
        self.assertEqual(bitext.lookup_with_location("Don Quijote de la Mancha", context, "astillero")[2].get("reference_kind"), "machine")
        # a published book is not labelled
        published = self.dir / "pub"
        published.mkdir()
        write_bitext_epub(published / "pub.epub")
        row = make_row("b", "astillero", context)
        IMPORTER.Importer(conn, FakeAnki(), FakeClient(), "KOReader Vocab", "KOReader Vocab",
                          bitext=IMPORTER.BitextIndex([published]))._attach_bitext(row)
        self.assertEqual(row.get("reference_kind", ""), "")

    def test_highlight_marks_passage_and_bolds_word(self):
        paragraph = "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza."
        out = IMPORTER.highlight_passage(paragraph, "Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.", bold="podadera")
        self.assertIn("<mark>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la <b>podadera</b>.</mark>", out)
        self.assertTrue(out.startswith("En un lugar"))

    def test_highlight_tolerates_quotes_whitespace_and_clipped_context(self):
        paragraph = "He said: “Don’t fail to visit him,” she urged.\nThat’s why."
        out = IMPORTER.highlight_passage(paragraph, '"Don\'t   fail to visit him,"')
        self.assertIn("<mark>“Don’t fail to visit him,”</mark>", out)
        clipped = IMPORTER.highlight_passage(
            "Primero. Camina por la orilla, despacio, demorando la vuelta. Luego.",
            ", despacio. Camina por la orilla, despacio, demorando la vuelta.",
            bold="demorando",
        )
        self.assertIn("<mark>Camina por la orilla, despacio, <b>demorando</b> la vuelta.</mark>", clipped)

    def test_highlight_falls_back_to_the_part_holding_the_word(self):
        paragraph = "El tipo se fue. Al ceñirle la espada, dijo la buena señora:"
        context = ("Al ceñirle la espada, dijo la buena señora:\n"
                   "—Dios haga a vuestra merced muy venturoso caballero y le dé ventura en lides.")
        out = IMPORTER.highlight_passage(paragraph, context, bold="ceñirle")
        self.assertIn("<mark>Al <b>ceñirle</b> la espada, dijo la buena señora</mark>", out)

    def test_first_bitextual_class_names_are_read_too(self):
        path = self.dir / "old.epub"
        import zipfile
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("OEBPS/content.opf", '<package><metadata><dc:title>Viejo</dc:title></metadata>'
                       '<manifest><item id="t" href="text.xhtml" media-type="application/xhtml+xml"/></manifest>'
                       '<spine><itemref idref="t"/></spine></package>')
            z.writestr("OEBPS/text.xhtml", '<html><body><p>Tenía en su casa una ama que pasaba de los cuarenta. '
                       '<a href="#n1" epub:type="noteref" class="note-ref">↔</a></p>'
                       '<aside id="n1" epub:type="footnote" class="translation-note"><p>He had in his house a housekeeper past forty.</p></aside>'
                       '</body></html>')
        index = IMPORTER.BitextIndex([path])
        index.refresh()
        self.assertEqual(index.lookup("Viejo", "una ama que pasaba de los cuarenta", "ama")[1],
                         "He had in his house a housekeeper past forty.")

    def test_highlight_without_match_is_plain_and_escaped(self):
        self.assertEqual(IMPORTER.highlight_passage("a < b", "nothing here"), "a &lt; b")
        self.assertEqual(IMPORTER.highlight_passage("", "x"), "")

    def test_paragraph_is_machine_translated_only_when_asked_and_unpublished(self):
        row = {"word": "podadera", "context": "así ensillaba el rocín como tomaba la podadera.",
               "paragraph": "Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.", "translate_paragraph": "1"}
        self.assertIn("Paragraph to translate", IMPORTER.enrichment_prompt(row))
        self.assertNotIn("Paragraph to translate", IMPORTER.enrichment_prompt({**row, "translate_paragraph": "0"}))
        self.assertNotIn("Paragraph to translate",
                         IMPORTER.enrichment_prompt({**row, "reference_translation": "Published."}))

    def test_machine_translation_fills_the_bottom_block_with_its_label(self):
        row = {"word": "podadera", "context": "así ensillaba el rocín como tomaba la podadera.",
               "paragraph": "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.",
               "translate_paragraph": "1"}
        fields = IMPORTER.bitext_fields(row, {
            "paragraph_translation": "In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing. He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.",
            "reference_sentence": "He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.",
        })
        self.assertEqual(fields["MachineTranslation"], "y")
        self.assertIn("<mark>He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.</mark>", fields["PublishedTranslation"])
        self.assertIn("<mark>así ensillaba el rocín como tomaba la <b>podadera</b>.</mark>", fields["PublishedSource"])
        self.assertEqual(IMPORTER.bitext_fields({"word": "x", "context": "x"}, {})["PublishedTranslation"], "")

    def test_source_line_lists_title_author_chapter_and_position(self):
        html_value = IMPORTER.source_html({"book_title": "Novelas ejemplares", "author": "Miguel de Cervantes",
                                           "chapter": "XII", "chapter_percent": "40", "book_percent": "57"})
        self.assertIn('<span class="title">Novelas ejemplares</span>', html_value)
        self.assertIn("Miguel de Cervantes", html_value)
        self.assertIn("Chapter XII, 40% in", html_value)
        self.assertIn("57% through the book", html_value)
        # A chapter named like the book is no chapter.
        self.assertNotIn("Chapter", IMPORTER.source_html({"book_title": "Don Quijote de la Mancha", "chapter": "Don Quijote de la Mancha"}))
        self.assertEqual(IMPORTER.source_html({}), "")

    def test_clipped_context_is_completed_from_the_paragraph(self):
        paragraph = 'El resto della concluían sayo de velarte, calzas de velludo para las fiestas, con sus pantuflos de lo mesmo, y los días de entresemana se honraba con su vellorí de lo más fino.' + " " + 'Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.' + " " + 'Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.'
        self.assertEqual(
            IMPORTER.complete_sentence("sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba",
                                       paragraph),
            'Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.',
        )
        # Dialogue with closing dashes, a new line as a boundary, and no match.
        self.assertEqual(IMPORTER.complete_sentence("dijo el cura", "Uno.\n—¡Ta, ta! —dijo el cura—. Otro."),
                         "—¡Ta, ta! —dijo el cura—.")
        self.assertEqual(IMPORTER.complete_sentence("no está aquí", paragraph), "no está aquí")
        self.assertEqual(IMPORTER.complete_sentence('Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.', paragraph), 'Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.')

    def test_front_hint_has_title_and_chapter_only(self):
        self.assertEqual(IMPORTER.front_hint({"book_title": "Novelas ejemplares", "chapter": "XIX",
                                              "book_percent": "75"}), "<i>Novelas ejemplares</i> · Chapter XIX")
        self.assertEqual(IMPORTER.front_hint({"book_title": "Don Quijote de la Mancha", "chapter": "Don Quijote de la Mancha"}),
                         "<i>Don Quijote de la Mancha</i>")
        self.assertEqual(IMPORTER.front_hint({}), "")

    def test_front_hint_can_be_hidden_by_style(self):
        self.assertTrue(args("--input", "x").front_hint)
        self.assertFalse(args("--input", "x", "--no-front-hint").front_hint)

    def test_etymology_is_shared_by_every_lookup_of_a_lemma(self):
        conn = IMPORTER.ensure_state_db(self.dir / "ety.sqlite3")
        client = IMPORTER.OpenAIClient("key", "m", IMPORTER.DictionaryEvidence(conn), 0, 0)
        calls = []
        client._request_json = lambda prompt, fields, oid, kind: calls.append(kind) or {"etymology": "From Latin."}
        enrichment = {"source_language": "Spanish"}
        first = client._etymology({"word": "arrastró"}, enrichment, "evidence", "a", "arrastrar")
        second = client._etymology({"word": "arrastrar"}, enrichment, "evidence", "b", "arrastrar")
        self.assertEqual((first, second, calls), ("From Latin.", "From Latin.", ["etymology"]))

    def test_prompt_without_reference_has_no_reference_section(self):
        self.assertNotIn("Reference translation", IMPORTER.enrichment_prompt({"word": "x", "context": "x"}))


if __name__ == "__main__":
    unittest.main()
