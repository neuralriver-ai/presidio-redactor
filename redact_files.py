"""Highlight or redact PII in every file in "unredacted files/".

Highlight mode marks PII in red (output -> "highlighted files/"); redact mode
replaces it with [Name]/[Email] tags and flattens PDFs to images so the original
text is removed (output -> "redacted files/"). Double-click and pick a mode, or:

    python redact_files.py [--mode highlight|redact] [--pii-threshold 0.5]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import warnings
from collections import Counter
from pathlib import Path


def _reexec_into_venv() -> None:
    """If a bundled .venv sits beside this file, re-run inside it so a
    double-click (which uses the system Python) still finds the packages."""
    here = Path(__file__).resolve().parent
    venv_py = here / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not venv_py.exists():
        return
    try:
        if Path(sys.executable).resolve() == venv_py.resolve():
            return  # already running inside it
    except OSError:
        return
    import subprocess
    try:
        proc = subprocess.run(
            [str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]]
        )
    except Exception:  # noqa: BLE001 - fall back to the current interpreter
        return
    raise SystemExit(proc.returncode)


_reexec_into_venv()

# Show only our own output, not library chatter (pypdf/presidio/spacy/onnxruntime).
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore")
logging.disable(logging.WARNING)

# Run from anywhere: add this file's own folder (for sibling modules in a
# standalone copy) and, if we're inside the repo, the dir holding the packages.
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
for _p in (_HERE, *_HERE.parents):
    if (_p / "ingest" / "anonymize.py").exists():
        sys.path.insert(0, str(_p))
        break

try:  # standalone: redact_formats.py sits beside this file
    from redact_formats import (  # noqa: E402
        ENTITY_LABELS, SUPPORTED_SUFFIXES, highlight_file, load_ocr,
    )
except ModuleNotFoundError:  # in-repo: tools/ is a package
    from tools.redact_formats import (  # noqa: E402
        ENTITY_LABELS, SUPPORTED_SUFFIXES, highlight_file, load_ocr,
    )

try:  # standalone: anonymize.py sits beside this file
    from anonymize import Anonymizer  # noqa: E402
except ModuleNotFoundError:  # in-repo: use the pipeline's package
    from ingest.anonymize import Anonymizer  # noqa: E402

BASE = Path(__file__).resolve().parent
IN_DIR = BASE / "unredacted files"
CONFIG = BASE / "config.json"
DEFAULT_THRESHOLD = 0.5


def _config_threshold() -> float:
    """Read pii_threshold from config.json, or the default if it's missing/bad."""
    try:
        value = float(json.loads(CONFIG.read_text(encoding="utf-8"))["pii_threshold"])
    except FileNotFoundError:
        return DEFAULT_THRESHOLD
    except (ValueError, KeyError, TypeError, OSError) as e:
        print(f"(Ignoring config.json: {e}; using {DEFAULT_THRESHOLD})")
        return DEFAULT_THRESHOLD
    return max(0.0, min(1.0, value))


def _ask_mode() -> str:
    print("What should I do with the personal info I find?")
    print("  [H] Highlight - mark it in red, keep the text (a preview)")
    print("  [R] Redact    - replace it with [Name]/[Email] tags")
    try:
        ans = input("H or R [H]: ").strip().lower()
    except EOFError:
        return "highlight"
    return "redact" if ans.startswith("r") else "highlight"


def _pause() -> None:
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close.")
        except EOFError:
            pass


def _finish_line(live: bool, last_len: int, text: str) -> None:
    if live:
        pad = " " * max(0, last_len - len(text))
        sys.stdout.write("\r" + text + pad + "\n")
        sys.stdout.flush()
    else:
        print(text)


def _summary(counts: Counter) -> str:
    """e.g. {'PERSON': 3, 'EMAIL_ADDRESS': 1} -> '3 names, 1 email'."""
    if not counts:
        return "no personal info found"
    parts = []
    for ent, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        word = ENTITY_LABELS.get(ent, ent).lower()
        if n != 1:
            word = word + "es" if word.endswith("s") else word + "s"
        parts.append(f"{n} {word}")
    return ", ".join(parts)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Highlight or redact PII in PDF/Word/Excel/PowerPoint files."
    )
    p.add_argument("--mode", choices=["highlight", "redact"],
                   help="highlight (mark in red) or redact (replace with [Name]).")
    p.add_argument("--pii-threshold", type=float, default=None,
                   help="0-1; higher = fewer false alarms. Overrides config.json "
                   "(default 0.5).")
    args = p.parse_args(argv)

    threshold = args.pii_threshold
    if threshold is None:
        threshold = _config_threshold()

    mode = args.mode
    if mode is None:
        mode = _ask_mode() if (sys.stdin and sys.stdin.isatty()) else "highlight"

    out_dir = BASE / ("redacted files" if mode == "redact" else "highlighted files")
    tag = " (redacted)" if mode == "redact" else " (highlighted)"
    verb = "Redacting" if mode == "redact" else "Highlighting"

    IN_DIR.mkdir(exist_ok=True)
    files = [
        f for f in sorted(IN_DIR.rglob("*"))
        if f.is_file() and f.suffix.lower() in SUPPORTED_SUFFIXES
    ]
    if not files:
        print(f"Put PDF/Word/Excel/PowerPoint files in:\n  {IN_DIR}\nthen run again.")
        return 1

    anon = Anonymizer(score_threshold=threshold)
    anon._ensure_engines()
    detect = anon.detect
    ocr = load_ocr()

    n = len(files)
    live = bool(sys.stdout and sys.stdout.isatty())
    print(f"{verb} {n} file(s)...\n")
    if ocr is None:
        print("  (Text inside images won't be checked — OCR is not installed.)\n")

    total: Counter = Counter()
    last_len = 0  # for clearing the live line
    for i, f in enumerate(files, 1):
        rel = f.relative_to(IN_DIR)
        out = out_dir / rel.with_name(f"{rel.stem}{tag}{rel.suffix.lower()}")
        prefix = f"  [{i}/{n}] {rel.as_posix()}"

        progress = None
        if live:
            def progress(frac, label, _p=prefix):
                nonlocal last_len
                line = f"{_p} ... {label} {int(frac * 100)}%"
                sys.stdout.write("\r" + line + " " * max(0, last_len - len(line)))
                sys.stdout.flush()
                last_len = len(line)
            progress(0.0, "starting")

        try:
            counts = highlight_file(f, out, detect, ocr, progress, mode)
        except Exception as e:  # noqa: BLE001 - one bad file shouldn't stop the rest
            _finish_line(live, last_len, f"{prefix} ... skipped ({type(e).__name__})")
            last_len = 0
            continue
        total.update(counts)
        _finish_line(live, last_len, f"{prefix} ... {_summary(counts)}")
        last_len = 0

    print(f"\nDone. Output is in:\n  {out_dir}")
    print(f"Total: {_summary(total)}")
    if mode == "redact":
        print(
            "\nNote: PDFs are flattened to images so the original text is removed.\n"
            "Always review the output — automated detection can miss or over-redact."
        )
    else:
        print(
            "\nWARNING: these copies still CONTAIN the personal data (only marked\n"
            "in red). They are NOT redacted or safe to share — treat as sensitive."
        )
        try:
            (out_dir / "READ ME - still contains personal data.txt").write_text(
                "These files HIGHLIGHT personal data; they do not remove it.\n"
                "They still contain all the original personal information and are\n"
                "NOT safe to share externally. Treat them as sensitive.\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    # Keep the window open on a double-click no matter what — success, "no files",
    # or a crash (e.g. setup not finished) — so it never just flashes and closes.
    try:
        _code = main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("\nSomething went wrong. If you haven't yet, run setup_redact.py "
              "first, then try again.")
        _code = 1
    _pause()
    raise SystemExit(_code)
