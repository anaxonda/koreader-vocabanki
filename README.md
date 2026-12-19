# vocabanki

Turn the words you look up while reading in [KOReader](https://koreader.rocks) into
[Anki](https://apps.ankiweb.net) cards. Each card has the sentence you read, what the word
means *there*, translations, an etymology, and the whole paragraph next to its translation.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/card-dark.png">
  <img alt="A card made from a lookup in Don Quijote" src="docs/card-light.png" width="600">
</picture>

It has two parts:

- **`vocabanki.koplugin`**, a KOReader plugin. It records every dictionary lookup with its
  whole sentence, where it is in the book, and the paragraph around it. It writes them to
  a file.
- **`vocabanki-importer`**, a small program for your computer. It reads that file, has a
  language model write the explanations, and adds the notes to Anki through
  [AnkiConnect](https://ankiweb.net/shared/info/2055492159).

You move the file from the e-reader to the computer with whatever you already use:
Syncthing, a cloud folder, or a USB cable.

## What a card has

- **Front:** the sentence, with the word in bold. Below it, small and optional: the book
  and chapter.
- **Back:**
  - the dictionary form and a short gloss
  - tags for frequency and register, and how often you have looked the word up
  - what the word means in this sentence, a natural and a literal translation, and an
    etymology where a dictionary source supports it (see [Languages](#languages))
  - a collocation or idiom, if there is one, and related words
  - at the bottom, the book, author and position ("Chapter XII, 40% in · 57% through the
    book", or the printed edition's page when the book has a page list), then the
    paragraph next to its translation, with your sentence highlighted in both
- An optional second card type asks you to fill in the word (`fill-in-cards = true`).

Every lookup gets its own card: looking a word up again in another sentence makes another
card, and both show "Looked up 2 times". Looking up the same word in the same sentence
again only raises the count.

### Bilingual books

If you read books made by [bitextual-epub](https://github.com/anaxonda/bitextual-epub), where every
paragraph links to its published translation in a footnote (↔), the plugin saves that
translation with the lookup. The card then uses it: the model reads the published
translation when explaining the word, which catches regional and figurative senses a model
gets wrong on its own. The bottom of the card shows the original paragraph next to the
published translation.

Books that bitextual-epub machine-translated (its `--translate` mode) work the same way,
but their notes are marked as machine-made: the card says "machine translation", and the
model is told the translation is only a guide.

For other books, the plugin saves the paragraph and the model translates it, marked
"machine translation" on the card. You can turn this off in the plugin settings.

## Requirements

- KOReader on any device (Kobo, Kindle, PocketBook, Android, …).
- Anki on a computer, with the AnkiConnect add-on.
- Python 3.11 or newer on that computer. The importer uses only the standard library.
- A language model:
  - an [OpenAI](https://platform.openai.com) or [OpenRouter](https://openrouter.ai) API
    key, or
  - any OpenAI-compatible server, such as a local [Ollama](https://ollama.com) or LM Studio.
- A way to get one file from the e-reader to the computer.

## Install the KOReader plugin

1. Copy the `vocabanki.koplugin` folder into KOReader's `plugins` folder on the device
   (`koreader/plugins/` on most devices; on a Kobo, `.adds/koreader/plugins/`).
2. Restart KOReader.

From then on every dictionary lookup is recorded. The settings are in
**Tools → More tools → Vocabulary to Anki**:

| Setting | |
|---|---|
| Record looked-up words | On or off. |
| Text saved with each word | Tap to switch: the sentence, the sentence with its neighbours, or the paragraph. It becomes the front of the card. |
| Translate paragraph when the book has no published translation | Saves the paragraph so the importer can add a machine translation to the card. |
| Remove words I delete in Vocabulary builder | Deleting a word in KOReader's Vocabulary builder also removes it from the export, and the importer suspends its card. |
| Export file location | Where the file for the importer is written; "Choose folder…" opens a folder browser. The default is a `vocabanki` folder in your home folder. Put it somewhere your sync tool copies to your computer. |
| Add earlier words from vocabulary builder | Adds words you looked up before installing the plugin, with the context the Vocabulary builder kept. It says how many first, and asks. |
| Write export file now / Status | |

Long-press any item for its explanation.

The plugin also writes a small `vocabanki_heartbeat.txt` next to the export once a day.
The importer warns you when it gets old, so you notice if the plugin stopped working, for
example after a KOReader update.

## Install the importer

```sh
uv tool install git+https://github.com/anaxonda/koreader-vocabanki
# or: pipx install git+https://github.com/anaxonda/koreader-vocabanki
```

Copy [`config.example.toml`](config.example.toml) to `~/.config/vocabanki/config.toml` and
edit it. At least set `input` (where the exported file arrives) and the language model.
Put the API key in `~/.config/vocabanki/env`:

```sh
OPENROUTER_API_KEY=sk-or-...
```

Then, with Anki open:

```sh
vocabanki-importer --once      # import once and exit
vocabanki-importer             # keep running and import whenever the file changes
```

[`config.example.toml`](config.example.toml) explains every setting. Each one can also be
given on the command line (`llm-model = "…"` is `--llm-model …`), which wins over the
file; `vocabanki-importer --help` lists them by topic.

### Running it in the background

- **Linux (systemd):** copy [`contrib/vocabanki-importer.service`](contrib/vocabanki-importer.service)
  to `~/.config/systemd/user/`, then `systemctl --user enable --now vocabanki-importer`.
- **macOS:** a launchd agent running `vocabanki-importer`, or cron with
  `vocabanki-importer --once`.
- **Windows:** Task Scheduler running `vocabanki-importer --once` every few minutes.

It only works while Anki is open, and waits quietly when it isn't. Desktop notifications
(when the API runs out of credit, when Anki's editor blocks an update, when the heartbeat
gets old) use `notify-send` on Linux and `osascript` on macOS. Elsewhere they only go to
the log.

## Languages

- **The book's language is detected for each lookup**, so any language the model knows
  works, and a book that mixes languages is fine. Each card is tagged with its language
  (e.g. `lang::italian`).
- **`native-language`** (default English) is the language the cards are written in:
  meanings, translations and the machine translation of the paragraph.
- **Etymologies** come from the sources in `etymology-sources`, tried in order until
  one has an entry for the word:

  ```toml
  etymology-sources = ["rae", "portail-lexical", "wiktionary"]   # the default
  ```

  | Source | What it is |
  |---|---|
  | `rae` | The Real Academia Española's dictionary, through [rae-api.com](https://rae-api.com). Spanish words only. Its free tier allows 100 words a day; after that it is skipped until the next day. |
  | `portail-lexical` | The CNRTL's [portail-lexical.fr](https://www.portail-lexical.fr). French words only. |
  | `wiktionary` | Wiktionary, through [kaikki.org](https://kaikki.org)'s extracts: English Wiktionary for every language, plus the Spanish, French, German, Portuguese, Russian, Dutch, Japanese, Korean and Turkish Wiktionaries. |
  | `model` | The language model writes one from what it knows. Always tried last, and the card labels it *Etymology · unverified*. |

  Leave a source out to skip it, or use `"none"` (`etymology-sources = []`) for no
  etymologies. Add `"model"` to get an etymology for every word, at about $0.0001 each.

  Why not just the model? In a test on 25 Spanish words checked against the Real
  Academia Española's dictionary, etymologies written from Wiktionary were never wrong
  and covered 23 words (the RAE itself covered 19). Written by the model with no entry,
  3 of 25 were confidently wrong, such as *matiz* "from Arabic *tamyīz*".

## Choosing what becomes a card

- **`since = 2026-12-01`**: only lookups from that date on.
- **`book = ["Quijote"]`** / **`skip-book = [...]`**: only, or not, books whose title
  contains the text.
- **`native-language`**: the language cards are written in. Lookups in that language are
  skipped, and `skip-language` lists more languages to skip.
- **Deleting a card in Anki** is respected: it is not created again.
- **Deleting a word in KOReader's vocabulary builder** removes it from the export (with
  the setting above), and its card is suspended and tagged `koreader_vocab::removed_in_koreader`.

Rows left out by a filter are just skipped; cards made before you added the filter stay.

## Editing cards

Edit cards in Anki as you like. The importer only rewrites a field it wrote itself and you
have not changed. Tag a note `edited` to protect all of it.

## Cost

With `openai/gpt-6-luna` through OpenRouter, a card costs about $0.0006 (December 2026).
That's one request for the card, plus one for the etymology when there is one; every
lookup of the same word shares that one. A thousand lookups
cost well under a dollar. A local model costs nothing.

## Privacy

The importer sends the following to the language model provider you choose:

- the looked-up word
- its sentence and paragraph
- the book title
- the published translation, if there is one

For etymologies it looks up the word (only the word) at the sources in
`etymology-sources` (see [Languages](#languages)). These are not official dictionary
APIs. Leave a source out to send nothing there.

Nothing else leaves your computer, and the plugin itself sends nothing anywhere.

## The exported file

A tab-separated file with one row per lookup. Columns:

- **The lookup:** `occurrence_id`, `word`, `highlight`, `context`, `book_title`,
  `context_mode`, `context_method`, `created_at`, `updated_at`, `source_path`,
  `source_location`, `origin`
- **Paragraph and translation:** `reference_translation`, `reference_source`, `paragraph`,
  `translate_paragraph`
- **Position:** `author`, `chapter`, `chapter_percent`, `book_percent`, `page`

Line breaks inside a field are written as `<br>`. Other tools can read it too.

## Development

```sh
pytest importer/tests                    # importer tests
ruff check importer
scripts/test-lua.sh /path/to/koreader    # plugin specs, inside a KOReader checkout with a built emulator
luacheck vocabanki.koplugin spec
```

The test text comes from *Don Quijote de la Mancha* (Cervantes, 1605) and John Ormsby's
English translation (1885), both in the public domain.

## License

[AGPL-3.0-or-later](LICENSE), like KOReader.
