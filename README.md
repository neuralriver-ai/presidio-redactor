# presidio-redactor

A small tool for finding personal information in documents and either marking it
or taking it out. It looks for names, email addresses, phone numbers, home
addresses and signatures in PDF, Word, Excel, PowerPoint, image (PNG/JPG/TIFF)
and text (TXT/CSV/Markdown) files, including text inside scanned images.

The program runs entirely locally using Presidio's python packages. 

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
