# presidio-redactor

A small tool for finding personal information in documents and either marking it
or taking it out. It looks for names, email addresses, phone numbers, home
addresses and signatures in PDF, Word, Excel and PowerPoint files, including text
that's part of a scanned image.

Everything happens on your own machine. Nothing is uploaded and there are no
accounts to set up; once it's installed you can unplug from the internet and it
still works. The detection comes from [Microsoft Presidio](https://microsoft.github.io/presidio/)
and [spaCy](https://spacy.io/).

There are two modes:

- **Highlight** marks the personal information in red and leaves the text in
  place, so you can see what was found.
- **Redact** takes it out and replaces it with tags like `[Name]` and `[Email]`.

## Installing it

You'll need Python 3.10 or newer. On Windows, tick "Add Python to PATH" on the
first screen of the installer.

Then run `setup_redact.py` (double-click it on Windows, or `python3 setup_redact.py`
in a terminal). The first run builds a private environment next to the script and
downloads the model it uses to spot names, which is about 560 MB, so give it a few
minutes. This is the only step that needs the internet.

## Using it

Put the files you want to check into the `unredacted files` folder (it shows up
next to the script after setup). Run `redact_files.py` and pick highlight or
redact when it asks. Highlighted copies go to `highlighted files`; redacted ones
go to `redacted files`.

To skip the prompt, run it from a terminal:

```
python redact_files.py --mode highlight
python redact_files.py --mode redact --pii-threshold 0.6
```

`--pii-threshold` runs from 0 to 1 and defaults to 0.5. Raise it if you're seeing
too many false positives.

## How the modes handle each format

Word, Excel and PowerPoint files keep their format either way: highlight marks
the text red, redact swaps it for `[Name]`/`[Email]` tags.

PDFs are the exception. Highlighting draws red marks over the text. Redacting
can't safely rewrite text inside a PDF, so instead each page is turned into an
image with the sensitive parts blacked out. That actually removes the underlying
text rather than just covering it, but it means the redacted PDF is no longer
selectable text and the file is a bit larger.

Text inside images gets the same treatment: a red box when highlighting, a solid
black fill when redacting.

## Worth knowing

A highlighted file is a preview, not a safe copy. It still contains all the
original information, only marked, so don't pass it on as if it were cleaned.

No automatic detection is perfect. It will occasionally miss something unusual or
flag something that isn't a person, like a heading, so look over the results
before relying on them.

On Windows, keep the folder somewhere with a short path such as
`C:\presidio-redactor`. A couple of the dependencies have very deeply nested
files, and a long path can hit the old 260-character limit.

On Mac and Linux, run it from a terminal with `python3 redact_files.py`.
Double-clicking a `.py` usually just opens an editor.

## What it catches

Emails, phone numbers and names are picked up reliably. Home addresses and
written signatures are more of a best guess and may need tuning. Company names,
locations, dates and amounts are left alone on purpose.

## License

MIT, © NeuralRiver. Built on Microsoft Presidio, spaCy, pdfplumber, pypdf,
pypdfium2, python-docx, openpyxl, python-pptx and RapidOCR, each under its own
license.
