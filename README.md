# presidio-redactor

This is a local redaction tool implementing Microsoft Presidio. It has a preview mode which highlights what PII would be redacted from a document using the tool, and a redact mode which performs redactions in place using anonymous placeholders.

The program runs entirely locally. 

## Installing it

You will need Python 3.10 or newer. On Windows, tick "Add Python to PATH" on the
first screen of the installer.

Then run `setup_redact.py` (double-click it on Windows, or `python3 setup_redact.py`
in a terminal).

## Using it

Put the files to redact/highlight into the `unredacted files` folder. Run `redact_files.py` and select highlight or
redact when it asks. Highlighted copies go to `highlighted files`; redacted ones
go to `redacted files`.

To skip the prompt, run it from a terminal:

```
python redact_files.py --mode highlight
python redact_files.py --mode redact --pii-threshold 0.6
```

`--pii-threshold` runs from 0 to 1 and defaults to 0.5. Raise it if you are
seeing too many false positives.

## Settings

To change the threshold without the command line, edit `pii_threshold` in
`config.json`. A `--pii-threshold` flag overrides it for that run.

## License

MIT, copyright NeuralRiver. Built on Microsoft Presidio, spaCy, pdfplumber,
pypdf, pypdfium2, python-docx, openpyxl, python-pptx and RapidOCR, each under its
own license.
