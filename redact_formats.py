"""Highlight (not remove) PII in .docx/.xlsx/.pptx/.pdf files, in their own format.

Detection is injected as ``detect(text) -> [span]`` (each span has ``.start``,
``.end``, ``.entity_type``) so these functions need no Presidio at import/test
time. Production passes ``ingest.anonymize.Anonymizer().detect``.
"""
from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path
from typing import Callable, List, Protocol


class Span(Protocol):
    start: int
    end: int
    entity_type: str


Detector = Callable[[str], List[Span]]

ENTITY_LABELS = {
    "PERSON": "Name",
    "EMAIL_ADDRESS": "Email",
    "PHONE_NUMBER": "Phone",
    "HOME_ADDRESS": "Home address",
    "SIGNATURE": "Signature",
}

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".gif"}
_TEXT_EXT = {".txt", ".csv", ".md"}
SUPPORTED_SUFFIXES = {".docx", ".xlsx", ".pptx", ".pdf"} | _IMAGE_EXT | _TEXT_EXT

_RED_HEX = "C00000"
_RED_RGB = (0xC0, 0x00, 0x00)
# Excel "Bad" style: light-red fill + dark-red bold text. Two independent cues so
# the mark survives a Google Sheets import that drops the fill (the red text
# still shows) and never leaves white-on-white invisible text.
_XLSX_FILL_HEX = "FFC7CE"   # light red
_XLSX_FONT_HEX = "9C0006"   # dark red


def _dedupe(spans: List[Span]) -> List[Span]:
    """Sorted, non-overlapping spans (longest wins on a tie)."""
    out: List[Span] = []
    last_end = -1
    for s in sorted(spans, key=lambda s: (s.start, -(s.end - s.start))):
        if s.start < last_end:
            continue
        out.append(s)
        last_end = s.end
    return out


def _run_pieces(run_text: str, run_start: int, spans: List[Span]):
    """Split one run against the spans overlapping it, into [(text, entity|None)].

    ``run_start`` is the run's offset in the paragraph text. Returns None when no
    span touches the run (caller leaves it unchanged).
    """
    run_end = run_start + len(run_text)
    local = [s for s in spans if s.start < run_end and s.end > run_start]
    if not local:
        return None
    pieces = []
    cursor = run_start
    for s in sorted(local, key=lambda s: s.start):
        a = max(s.start, run_start)
        b = min(s.end, run_end)
        if a > cursor:
            pieces.append((run_text[cursor - run_start:a - run_start], None))
        pieces.append((run_text[a - run_start:b - run_start], s.entity_type))
        cursor = b
    if cursor < run_end:
        pieces.append((run_text[cursor - run_start:run_end - run_start], None))
    return pieces


def _label_summary(spans: List[Span]) -> str:
    return ", ".join(sorted(
        {ENTITY_LABELS.get(s.entity_type, s.entity_type) for s in spans}
    ))


def _redact_text(text: str, spans: List[Span]) -> str:
    """Replace each PII span with a ``[Label]`` tag (e.g. ``[Name]``)."""
    out = []
    cursor = 0
    for s in sorted(_dedupe(spans), key=lambda s: s.start):
        out.append(text[cursor:s.start])
        out.append(f"[{ENTITY_LABELS.get(s.entity_type, s.entity_type)}]")
        cursor = s.end
    out.append(text[cursor:])
    return "".join(out)


_MIN_IMAGE_PX = 40
_RASTER_EXT = {"png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff"}


def load_ocr():
    """A RapidOCR engine, or None if OCR deps are missing (best-effort)."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:  # noqa: BLE001
        return None
    return RapidOCR()


def _box_image(pil, detect: Detector, ocr, mode: str = "highlight") -> Counter:
    """OCR a PIL image and mark each region whose text contains PII: a red box +
    label (highlight) or a solid black fill (redact). Mutates ``pil``."""
    import numpy as np
    from PIL import ImageDraw, ImageFont

    counts: Counter = Counter()
    try:
        result, _ = ocr(np.array(pil)[:, :, ::-1])  # RGB -> BGR
    except Exception:  # noqa: BLE001
        return counts
    if not result:
        return counts

    draw = ImageDraw.Draw(pil)
    try:
        font = ImageFont.truetype("arialbd.ttf", 14)
    except Exception:  # noqa: BLE001
        font = ImageFont.load_default()

    for box, text, _score in result:
        spans = detect(text)
        if not spans:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if mode == "redact":
            draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))
        else:
            draw.rectangle([x0, y0, x1, y1], outline=(255, 30, 30), width=3)
            label = _label_summary(spans)
            tb = draw.textbbox((0, 0), label, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            ly = y0 - th - 4 if y0 - th - 4 >= 0 else y1 + 2
            draw.rectangle([x0, ly, x0 + tw + 6, ly + th + 4], fill=(255, 30, 30))
            draw.text((x0 + 3, ly + 2), label, fill=(255, 255, 255), font=font)
        for s in spans:
            counts[s.entity_type] += 1
    return counts


def _box_ooxml_images(path: Path, detect: Detector, ocr, progress=None,
                      mode: str = "highlight") -> Counter:
    """Box PII inside every raster image in an OOXML (docx/xlsx/pptx) file,
    rewriting the archive with the marked-up images."""
    import io
    import zipfile

    from PIL import Image

    counts: Counter = Counter()
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        blobs = {n: z.read(n) for n in names}

    media = [
        n for n in names
        if "/media/" in n.lower()
        and (n.lower().rsplit(".", 1)[-1] if "." in n else "") in _RASTER_EXT
    ]
    changed = False
    for j, n in enumerate(media, 1):
        if progress:
            progress(j / (len(media) or 1), "reading images")
        ext = n.lower().rsplit(".", 1)[-1]
        try:
            pil = Image.open(io.BytesIO(blobs[n])).convert("RGB")
        except Exception:  # noqa: BLE001 - vector/EMF/WMF etc.
            continue
        if pil.width < _MIN_IMAGE_PX or pil.height < _MIN_IMAGE_PX:
            continue
        c = _box_image(pil, detect, ocr, mode)
        if not c:
            continue
        counts += c
        fmt = {"jpg": "JPEG", "jpeg": "JPEG", "tif": "TIFF", "tiff": "TIFF"}.get(
            ext, ext.upper()
        )
        buf = io.BytesIO()
        pil.save(buf, format=fmt)
        blobs[n] = buf.getvalue()
        changed = True

    if changed:
        ordered = [n for n in names if n == "[Content_Types].xml"] + [
            n for n in names if n != "[Content_Types].xml"
        ]
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for n in ordered:
                z.writestr(n, blobs[n])
    return counts


def highlight_docx(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                   progress=None, mode: str = "highlight") -> Counter:
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.text.run import Run

    doc = Document(str(in_path))
    counts: Counter = Counter()

    paragraphs = list(_iter_docx_paragraphs(doc))
    for i, paragraph in enumerate(paragraphs):
        if progress and i % 10 == 0:
            progress(i / (len(paragraphs) or 1), "reading text")
        runs = paragraph.runs
        if not runs:
            continue
        full = "".join(r.text for r in runs)
        if not full.strip():
            continue
        spans = _dedupe(detect(full))
        if not spans:
            continue
        for s in spans:
            counts[s.entity_type] += 1

        if mode == "redact":  # replace text; keep run 0's formatting, empty rest
            runs[0].text = _redact_text(full, spans)
            for r in runs[1:]:
                r.text = ""
            continue

        offset = 0
        for r in list(runs):
            rtext = r.text
            run_start = offset
            offset += len(rtext)
            pieces = _run_pieces(rtext, run_start, spans)
            if pieces is None:
                continue
            template = copy.deepcopy(r._element)
            r.text = pieces[0][0]
            if pieces[0][1]:
                r.font.highlight_color = WD_COLOR_INDEX.RED
            anchor = r._element
            for text, entity in pieces[1:]:
                new_el = copy.deepcopy(template)
                anchor.addnext(new_el)
                nr = Run(new_el, paragraph)
                nr.text = text
                if entity:
                    nr.font.highlight_color = WD_COLOR_INDEX.RED
                anchor = new_el

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    if ocr is not None:
        counts += _box_ooxml_images(out_path, detect, ocr, progress, mode)
    return counts


def _iter_docx_paragraphs(container):
    from docx.document import Document as _Doc

    def walk(parent):
        for p in parent.paragraphs:
            yield p
        for table in parent.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from walk(cell)

    yield from walk(container)
    if isinstance(container, _Doc):
        for section in container.sections:
            for hf in (
                section.header,
                section.footer,
                section.first_page_header,
                section.first_page_footer,
                section.even_page_header,
                section.even_page_footer,
            ):
                if hf is not None:
                    yield from walk(hf)


def highlight_pptx(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                   progress=None, mode: str = "highlight") -> Counter:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.text.text import _Run

    prs = Presentation(str(in_path))
    counts: Counter = Counter()

    def mark(run):  # slides have no text-highlight; use red bold
        run.font.bold = True
        run.font.color.rgb = RGBColor(*_RED_RGB)

    def iter_shapes(shapes):
        for shape in shapes:
            yield shape
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from iter_shapes(shape.shapes)

    def process_text_frame(tf):
        for paragraph in tf.paragraphs:
            runs = paragraph.runs
            if not runs:
                continue
            full = "".join(r.text for r in runs)
            if not full.strip():
                continue
            spans = _dedupe(detect(full))
            if not spans:
                continue
            for s in spans:
                counts[s.entity_type] += 1

            if mode == "redact":
                runs[0].text = _redact_text(full, spans)
                for r in runs[1:]:
                    r.text = ""
                continue

            offset = 0
            for r in list(runs):
                rtext = r.text
                run_start = offset
                offset += len(rtext)
                pieces = _run_pieces(rtext, run_start, spans)
                if pieces is None:
                    continue
                template = copy.deepcopy(r._r)
                r.text = pieces[0][0]
                if pieces[0][1]:
                    mark(r)
                anchor = r._r
                for text, entity in pieces[1:]:
                    new_r = copy.deepcopy(template)
                    anchor.addnext(new_r)
                    nr = _Run(new_r, paragraph)
                    nr.text = text
                    if entity:
                        mark(nr)
                    anchor = new_r

    frames = []
    for slide in prs.slides:
        for shape in iter_shapes(slide.shapes):
            if shape.has_text_frame:
                frames.append(shape.text_frame)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        frames.append(cell.text_frame)
    for i, tf in enumerate(frames):
        if progress and i % 5 == 0:
            progress(i / (len(frames) or 1), "reading text")
        process_text_frame(tf)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    if ocr is not None:
        counts += _box_ooxml_images(out_path, detect, ocr, progress, mode)
    return counts


def highlight_xlsx(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                   progress=None, mode: str = "highlight") -> Counter:
    from openpyxl import load_workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill

    wb = load_workbook(str(in_path))
    counts: Counter = Counter()
    fill = PatternFill(fill_type="solid", fgColor="FF" + _XLSX_FILL_HEX)

    total_rows = sum(ws.max_row for ws in wb.worksheets) or 1
    done = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            if progress and done % 50 == 0:
                progress(done / total_rows, "reading text")
            done += 1
            for cell in row:
                value = cell.value
                if not isinstance(value, str) or not value.strip():
                    continue
                if value.lstrip().startswith("="):  # formula, not a value
                    continue
                spans = detect(value)
                if not spans:
                    continue
                for s in spans:
                    counts[s.entity_type] += 1
                if mode == "redact":
                    cell.value = _redact_text(value, spans)
                    continue
                cell.fill = fill  # Excel can't mark part of a cell; fill it all
                base = cell.font
                cell.font = Font(
                    name=base.name,
                    size=base.size,
                    bold=True,
                    italic=base.italic,
                    color="FF" + _XLSX_FONT_HEX,  # readable even if fill is dropped
                )
                cell.comment = Comment(
                    f"PII detected: {_label_summary(spans)}", "Redaction demo"
                )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    if ocr is not None:
        counts += _box_ooxml_images(out_path, detect, ocr, progress, mode)
    return counts


def _redact_pdf(in_path: Path, out_path: Path, detect: Detector, ocr,
                progress=None, scale: float = 2.0) -> Counter:
    """Secure redaction: render each page to an image, burn black boxes over PII
    (text-layer words + OCR'd image text), and write an image-only PDF. The
    original text layer is gone, not merely covered."""
    import pdfplumber
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    counts: Counter = Counter()
    doc = pdfium.PdfDocument(str(in_path))
    images = []
    try:
        with pdfplumber.open(str(in_path)) as plumber:
            npages = len(plumber.pages)
            for i, page in enumerate(plumber.pages):
                if progress:
                    progress(i / npages, "redacting")
                boxes = []  # (x0, top, x1, bottom) in PDF points
                words = page.extract_words(use_text_flow=True)
                if words:
                    parts, ranges, pos = [], [], 0
                    for w in words:
                        t = w["text"]
                        ranges.append((pos, pos + len(t), w))
                        parts.append(t)
                        pos += len(t) + 1
                        parts.append(" ")
                    spans = _dedupe(detect("".join(parts)))
                    for s in spans:
                        counts[s.entity_type] += 1
                    for a, b, w in ranges:
                        if any(a < s.end and b > s.start for s in spans):
                            boxes.append((w["x0"], w["top"], w["x1"], w["bottom"]))

                render = doc[i].render(scale=scale).to_pil().convert("RGB")
                draw = ImageDraw.Draw(render)
                for x0, top, x1, bottom in boxes:
                    draw.rectangle(
                        [x0 * scale, top * scale, x1 * scale, bottom * scale],
                        fill=(0, 0, 0),
                    )
                if ocr is not None:  # catch text baked into images on the page
                    import numpy as np
                    try:
                        result, _ = ocr(np.array(render)[:, :, ::-1])
                    except Exception:  # noqa: BLE001
                        result = None
                    for box, txt, _score in result or []:
                        sp = detect(txt)
                        if not sp:
                            continue
                        xs = [p[0] for p in box]
                        ys = [p[1] for p in box]
                        draw.rectangle([min(xs), min(ys), max(xs), max(ys)],
                                       fill=(0, 0, 0))
                        for s in sp:
                            counts[s.entity_type] += 1
                images.append(render)
    finally:
        doc.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if images:
        images[0].save(str(out_path), save_all=True,
                       append_images=images[1:], format="PDF")
    return counts


def highlight_pdf(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                  progress=None, mode: str = "highlight") -> Counter:
    """pdfplumber (word boxes) + pypdf (highlight annotations). pypdf is BSD;
    PyMuPDF (AGPL) is deliberately avoided. Boxes use the unrotated page space,
    so a ``/Rotate`` page can be slightly offset.

    Redact mode flattens each page to an image with black boxes burned in, so the
    original text is removed (not just covered) — see ``_redact_pdf``.
    """
    if mode == "redact":
        return _redact_pdf(in_path, out_path, detect, ocr, progress)

    import pdfplumber
    import pypdf
    from pypdf.annotations import Highlight
    from pypdf.generic import ArrayObject, FloatObject, NameObject

    counts: Counter = Counter()
    writer = pypdf.PdfWriter(clone_from=str(in_path))  # clone, not append: keeps
    # the original structure (incl. internal links) and skips pypdf's page-merge
    # link-remapping, which warns "Annotation sizes differ" on linked PDFs.

    with pdfplumber.open(str(in_path)) as pdf:
        npages = len(pdf.pages)
        for page_index, page in enumerate(pdf.pages):
            if progress:
                progress(page_index / npages, "reading text")
            words = page.extract_words(use_text_flow=True)
            if not words:
                continue
            parts: List[str] = []
            word_ranges = []  # (char_start, char_end, word)
            pos = 0
            for w in words:
                t = w["text"]
                word_ranges.append((pos, pos + len(t), w))
                parts.append(t)
                pos += len(t)
                parts.append(" ")
                pos += 1
            text = "".join(parts)

            spans = _dedupe(detect(text))
            if not spans:
                continue
            for s in spans:
                counts[s.entity_type] += 1

            height = page.height
            for a, b, w in word_ranges:
                if not any(a < s.end and b > s.start for s in spans):
                    continue
                x0, x1 = w["x0"], w["x1"]
                y0 = height - w["bottom"]  # PDF origin is bottom-left
                y1 = height - w["top"]
                quad = [x0, y1, x1, y1, x0, y0, x1, y0]
                ann = Highlight(
                    rect=(x0, y0, x1, y1),
                    quad_points=ArrayObject([FloatObject(v) for v in quad]),
                )
                ann[NameObject("/C")] = ArrayObject(
                    [FloatObject(c) for c in (1.0, 0.0, 0.0)]
                )
                writer.add_annotation(page_number=page_index, annotation=ann)

    if ocr is not None:
        pages = writer.pages
        for pi, page in enumerate(pages):
            if progress:
                progress(pi / (len(pages) or 1), "reading images")
            try:
                images = list(page.images)
            except Exception:  # noqa: BLE001
                continue
            for img in images:
                try:
                    pil = img.image.convert("RGB")
                except Exception:  # noqa: BLE001
                    continue
                if pil.width < _MIN_IMAGE_PX or pil.height < _MIN_IMAGE_PX:
                    continue
                c = _box_image(pil, detect, ocr)
                if not c:
                    continue
                counts += c
                try:
                    img.replace(pil)
                except Exception:  # noqa: BLE001
                    pass

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as fh:
        writer.write(fh)
    return counts


def highlight_image(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                    progress=None, mode: str = "highlight") -> Counter:
    """Standalone image: OCR it, then box (highlight) or black out (redact) the
    regions whose text contains PII. Without OCR there is no text to find, so the
    image is copied through unchanged."""
    from PIL import Image

    counts: Counter = Counter()
    if ocr is None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(Path(in_path).read_bytes())
        return counts

    if progress:
        progress(0.0, "reading image")
    pil = Image.open(str(in_path)).convert("RGB")
    counts += _box_image(pil, detect, ocr, mode)

    ext = Path(out_path).suffix.lower().lstrip(".")
    fmt = {"jpg": "JPEG", "jpeg": "JPEG", "tif": "TIFF", "tiff": "TIFF"}.get(
        ext, ext.upper()
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pil.save(str(out_path), format=fmt)
    if progress:
        progress(1.0, "done")
    return counts


def _highlight_line_html(text: str, spans: List[Span], html_mod) -> str:
    out, cursor = [], 0
    for s in sorted(spans, key=lambda s: s.start):
        out.append(html_mod.escape(text[cursor:s.start]))
        out.append(
            '<span style="background:#ff1e1e;color:#fff;border-radius:3px">'
            + html_mod.escape(text[s.start:s.end]) + "</span>"
        )
        cursor = s.end
    out.append(html_mod.escape(text[cursor:]))
    return "".join(out)


def highlight_text(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                   progress=None, mode: str = "highlight") -> Counter:
    """Plain text / CSV / Markdown. Redact replaces PII with [Label] tags and
    keeps the format; highlight has no colour in plain text, so it writes an HTML
    preview with the PII marked in red (see ``output_suffix``)."""
    import html as html_mod

    counts: Counter = Counter()
    lines = Path(in_path).read_text(encoding="utf-8", errors="replace").splitlines()
    n = len(lines) or 1
    out_body = []
    for i, line in enumerate(lines):
        if progress and i % 50 == 0:
            progress(i / n, "reading text")
        spans = _dedupe(detect(line))
        for s in spans:
            counts[s.entity_type] += 1
        if mode == "redact":
            out_body.append(_redact_text(line, spans) if spans else line)
        else:
            out_body.append(_highlight_line_html(line, spans, html_mod))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "redact":
        out_path.write_text("\n".join(out_body), encoding="utf-8")
    else:
        out_path.write_text(
            "<!doctype html><meta charset=utf-8>\n"
            '<pre style="white-space:pre-wrap;font-family:monospace">\n'
            + "\n".join(out_body) + "\n</pre>\n",
            encoding="utf-8",
        )
    return counts


def output_suffix(in_suffix: str, mode: str) -> str:
    """The output extension for a given input. Text files highlight to HTML
    (plain text can't show colour); everything else keeps its extension."""
    suffix = in_suffix.lower()
    if suffix in _TEXT_EXT and mode != "redact":
        return ".html"
    return suffix


_HIGHLIGHTERS = {
    ".docx": highlight_docx,
    ".xlsx": highlight_xlsx,
    ".pptx": highlight_pptx,
    ".pdf": highlight_pdf,
}
_HIGHLIGHTERS.update({e: highlight_image for e in _IMAGE_EXT})
_HIGHLIGHTERS.update({e: highlight_text for e in _TEXT_EXT})


def highlight_file(in_path: Path, out_path: Path, detect: Detector, ocr=None,
                   progress=None, mode: str = "highlight") -> Counter:
    fn = _HIGHLIGHTERS.get(Path(in_path).suffix.lower())
    if fn is None:
        raise ValueError(f"Unsupported file type: {Path(in_path).suffix}")
    return fn(Path(in_path), Path(out_path), detect, ocr, progress, mode)
