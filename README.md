# presidio-redactor

Find personal information — **names, emails, phone numbers, home addresses,
signatures** — in your documents and either **highlight** it (mark in red, keep
the text) or **redact** it (replace with `[Name]`, `[Email]`, … tags).

Runs **entirely on your own computer** — no cloud, no accounts, nothing is
uploaded. Detection is powered by [Microsoft Presidio](https://microsoft.github.io/presidio/)
+ [spaCy](https://spacy.io/).

Works on: **PDF, Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`)** —
including text baked into images (OCR).

---

## Setup (once)

1. Install **Python 3.10+** from <https://www.python.org/downloads/>. On Windows,
   tick **"Add Python to PATH"** on the first screen.
2. Run **`setup_redact.py`** (double-click on Windows, or `python3 setup_redact.py`).
   It creates a private virtual environment next to the script and installs the
   pinned dependencies plus the language model (~560 MB, downloaded once). Your
   system Python is left untouched.

Setup is the only step that needs internet. After it, the tool runs **fully
offline** — your documents never leave your machine.

## Usage

1. Put your files in the **`unredacted files/`** folder (created next to the
   script on first run).
2. Run **`redact_files.py`** (double-click, or `python3 redact_files.py`) and
   choose a mode:
   - **Highlight** → marked-up copies in `highlighted files/`
   - **Redact** → cleaned copies in `redacted files/`

Command line:

```
python redact_files.py --mode highlight        # or: redact
python redact_files.py --mode redact --pii-threshold 0.6
```

`--pii-threshold` (0–1, default 0.5): higher = fewer false positives.

## What each mode produces

| Format | Highlight | Redact |
|--------|-----------|--------|
| Word / Excel / PowerPoint | PII marked in red | PII text replaced with `[Name]`, `[Email]`, … |
| PDF | red highlight annotations | page **flattened to an image** with black boxes — the original text is removed, not just covered |
| Images (inside any file) | red box + label | region filled solid black |

## Important notes

- **Highlight is a preview, not a cleaned file.** Highlighted copies still
  contain all the original personal data — do **not** treat them as safe to share.
- **Redacted PDFs become images** (not text-selectable, larger files). That's the
  cost of removing the underlying text rather than merely hiding it.
- **Always review the output.** Automated detection can miss unusual cases or
  over-mark (e.g. a heading that looks like a name).
- **Windows:** keep the folder path short (e.g. `C:\presidio-redactor`) — some
  dependencies have deeply nested files that can hit the 260-character path limit.
- **Mac/Linux:** run from a terminal (`python3 redact_files.py`); double-clicking
  a `.py` opens an editor.

## Privacy

Everything runs locally. After setup you can disconnect from the internet and it
still works. No document content is ever sent anywhere; there is no telemetry.

## Detection

Reliable: emails, phone numbers, person names. Heuristic (may need tuning): home
addresses and textual signatures. Company names, locations, dates, and monetary
amounts are deliberately left intact.

## License

[MIT](LICENSE) © NeuralRiver. Built on Microsoft Presidio, spaCy, pdfplumber,
pypdf, pypdfium2, python-docx, openpyxl, python-pptx, and RapidOCR — each under
its own permissive license.
