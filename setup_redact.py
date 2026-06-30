"""One-time install for the PII Highlighter.

Double-click, or: python setup_redact.py

Creates a private virtual environment (.venv) beside this file and installs the
pinned dependencies into it — your system Python is left untouched. Needs
internet for this one-time install; after it the tool runs fully offline.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
LOCK = HERE / "requirements.lock"   # pinned + hashed (preferred)
REQ = HERE / "requirements.txt"     # fallback (version ranges)
SPACY_MODEL = "en_core_web_lg"
IN_DIR = HERE / "unredacted files"  # where the user drops files to process


def _run(args) -> None:
    print(">", " ".join(str(a) for a in args))
    subprocess.check_call([str(a) for a in args])


def _venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _pause() -> None:
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close.")
        except EOFError:
            pass


def main() -> int:
    req = LOCK if LOCK.exists() else REQ
    print(f"Setup, using {req.name}\n")
    try:
        if not _venv_python().exists():
            print("Creating private environment (.venv)...")
            _run([sys.executable, "-m", "venv", VENV])
        py = _venv_python()

        _run([py, "-m", "pip", "install", "--upgrade", "pip"])
        install = [py, "-m", "pip", "install"]
        if req is LOCK:
            install += ["--require-hashes"]
        _run(install + ["-r", req])

        # The language model is pinned + hash-verified in the lock, so it is
        # installed by the command above. Only fetch it separately when falling
        # back to the unpinned requirements.txt.
        if req is REQ:
            _run([py, "-m", "spacy", "download", SPACY_MODEL])
    except subprocess.CalledProcessError as e:
        print(f"\nSetup failed (exit {e.returncode}). Send this output to your contact.")
        _pause()
        return 1

    IN_DIR.mkdir(exist_ok=True)  # ready for the user to drop files into

    print("\nSetup complete.")
    print(f"Put the files you want to process in: {IN_DIR}")
    print("Then run redact_files.py.")
    _pause()
    return 0


if __name__ == "__main__":
    try:
        _code = main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - keep the window open to show the error
        import traceback
        traceback.print_exc()
        _pause()
        _code = 1
    raise SystemExit(_code)
