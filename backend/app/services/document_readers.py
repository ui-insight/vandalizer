"""Multi-format text extraction (PDF, DOCX, XLSX, HTML, etc.).

Ported from Flask app/utilities/document_readers.py.
All functions are synchronous — safe for Celery workers.
"""

from __future__ import annotations

import codecs
import io
import logging
import os
import re
import tempfile
import unicodedata
from collections.abc import Callable, Collection, Iterator
from datetime import date, datetime, time
from typing import TYPE_CHECKING, IO, Any, NoReturn

from markitdown import MarkItDown

if TYPE_CHECKING:
    from app.utils.file_validation import ImageHeader
    from pdf_inspector import PdfClassification, PagesExtractionResult
    from pymupdf import Page
    from xml.etree.ElementTree import Element

from app.services import pdf_hidden_text

logger = logging.getLogger(__name__)


class DocumentReadError(RuntimeError):
    """Text extraction failed for a document.

    Raised instead of returning an error-message string as if it were the
    document's text — a returned placeholder is indistinguishable from real
    content downstream (it gets token-counted, chunked, and embedded), so a
    crashed reader must fail the document visibly instead.
    """


class UnreadableFileError(DocumentReadError):
    """The file's own bytes are the problem; reading it again cannot succeed.

    A damaged workbook, a binary under a text extension, another format
    renamed. A plain ``DocumentReadError`` may be a reader crash that a retry
    gets past; this one is final, so the document is marked not retryable and
    the user is told what to do with the file instead of offered Retry.
    """


MIN_PDF_TEXT_LENGTH = 100
MAX_XLSX_COMMENT_LEN = 500

# Below this classifier confidence we don't trust the local fast path and
# fall through to the existing OCR-first flow — same "prefer accuracy over
# speed when unsure" posture as the rest of this module.
_PDF_INSPECTOR_MIN_CONFIDENCE = 0.8

# Grayscale levels below 250 in a rendered page.
_INK_PIXELS = re.compile(rb"[\x00-\xf9]")

# A page whose reading holds fewer characters than this while a picture covers
# at least this fraction of it is a picture of content — a scanned or pasted
# page — with at most a page label or stamp read off the top. The reading
# missed the page, even though it is not empty.
_UNREAD_PAGE_MAX_CHARS = 40
_UNREAD_PAGE_IMAGE_COVERAGE = 0.5

# When the fast path's full parse flags at most this many pages, only those
# pages go to OCR, one request each, and the pages it read stay as read. More
# than this and the whole document goes to OCR in one request, as before.
_MAX_PAGES_OCR_ONE_BY_ONE = 10

# The whole-document OCR coverage check. A page whose text layer has at least
# _COVERAGE_MIN_WORDS words found on no other page, fewer than
# _COVERAGE_MIN_FRACTION of which appear anywhere in the OCR text, is a page
# OCR left out.
_COVERAGE_MIN_WORDS = 15
_COVERAGE_MIN_FRACTION = 0.2
_COVERAGE_WORD_RE = re.compile(r"[a-z0-9]{3,}")


# A table cell that is exactly the pandas/openpyxl NaN sentinel, and nothing
# else. Anchored to cell boundaries so real words survive: a blind
# str.replace("NaN", "") corrupted a PI surname (Nanjing, NaNoparticle) and
# any prose that happened to contain the letters.
_NAN_CELL_RE = re.compile(r"(?<=\|)(\s*)(?:NaN|nan|NAN)(\s*)(?=\|)")


def clean_markdown_nans(markdown_content: str) -> str:
    """Blank out NaN-only table cells in markdown content."""
    cleaned = _NAN_CELL_RE.sub(r"\1\2", markdown_content)

    lines = cleaned.split("\n")
    filtered_lines = []
    for line in lines:
        if "|" in line:
            cells = [cell.strip() for cell in line.split("|")[1:-1]]
            if any(cell and cell != "---" for cell in cells) or all(
                cell in ["---", ""] for cell in cells
            ):
                filtered_lines.append(line)
        else:
            filtered_lines.append(line)

    return "\n".join(filtered_lines)


# Containers and executables that MarkItDown would otherwise "convert": its
# zip converter walks archives and renders every member it can, and its
# plain-text converter accepts any file that charset detection assigns *some*
# charset to — so an archive or an .exe could ingest as a successfully
# processed document without ever reaching the gated text reader (#834).
_ARCHIVE_OR_EXECUTABLE_EXTENSIONS = frozenset({
    "zip", "7z", "rar", "tar", "gz", "tgz", "bz2", "xz", "jar", "war", "apk",
    "iso", "dmg", "exe", "dll", "so", "bin", "class", "pyc", "o",
})
# Leading bytes of the same families: zip (PK), 7z, RAR, gzip, PE/DOS (MZ),
# ELF, and Java class / Mach-O fat (CAFEBABE).
_ARCHIVE_OR_EXECUTABLE_MAGIC = (
    b"PK\x03\x04", b"7z\xbc\xaf", b"Rar!", b"\x1f\x8b", b"MZ", b"\x7fELF",
    b"\xca\xfe\xba\xbe",
)
# Document formats that legitimately ARE zip archives; their bytes start with
# PK and must not be refused by the magic check.
_ZIP_BASED_DOCUMENT_EXTENSIONS = frozenset({
    "docx", "xlsx", "pptx", "odt", "ods", "odp", "epub",
    "docm", "xlsm", "pptm", "xlsb", "dotx", "xltx", "potx",
})


def _looks_like_archive_or_executable(file_path: str, file_extension: str) -> bool:
    """Whether a file is a container or executable by name or leading bytes.

    The extension exemption for zip-based document formats applies to the
    magic check only: a .zip is refused whatever it holds, while a .docx is
    let through to the converter that knows how to read one.
    """
    ext = file_extension.lower().lstrip(".")
    if ext in _ZIP_BASED_DOCUMENT_EXTENSIONS:
        return False
    if ext in _ARCHIVE_OR_EXECUTABLE_EXTENSIONS:
        return True
    with open(file_path, "rb") as f:
        head = f.read(8)
    return head.startswith(_ARCHIVE_OR_EXECUTABLE_MAGIC)


def convert_to_markdown(doc_path: str, keep_data_uris: bool = True) -> str:
    """Convert a document to Markdown format using MarkItDown.

    Archives and executables are refused here, before MarkItDown sees them,
    with the same actionable ``DocumentReadError`` the gated text reader
    raises for a binary — so every call site (upload, chat attachment, the
    unknown-extension fallback) refuses them the same way.
    """
    ext = os.path.splitext(doc_path)[1].lstrip(".").lower()
    if _looks_like_archive_or_executable(doc_path, ext):
        _refuse_binary(doc_path, ext)
    md = MarkItDown(enable_plugins=False)
    result = md.convert(doc_path, keep_data_uris=keep_data_uris)
    return clean_markdown_nans(result.text_content)


def extract_text_from_pdf(pdf_path: str, report: dict | None = None) -> str:
    """Extract text from a PDF using PyMuPDF. See _pymupdf_extract_with_pages for the page-aware variant.

    ``report``, when given, receives ``{"hidden_text_unchecked": True}`` if the
    hidden-text scrub could not inspect the file (see pdf_hidden_text).
    """
    text, _ = _pymupdf_extract_with_pages(pdf_path)
    scrubbed, _ = pdf_hidden_text.scrub_pdf(pdf_path, text, report=report)
    return scrubbed


# A table cell holding only a number: 35,767 / $724,298.58 / (1,200.00) / 12.5%
_NUMERIC_CELL = re.compile(r"[(\-−]?[$€£]?\s?\d[\d,]*(?:\.\d+)?%?\)?")


def _is_numeric_cell(text: str) -> bool:
    return bool(_NUMERIC_CELL.fullmatch(text.strip()))


# A value a form fills in: an amount, a date, or an identifier with digits in
# it (L24AC00293-00, 0051049525-00010, C8WLYVK4EYL1).
_FORM_DATE = re.compile(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}")
_FORM_ID = re.compile(r"(?=(?:\D*\d){2})[A-Za-z0-9][A-Za-z0-9\-.]{2,30}")
# What sits between a form label and its value: leader dots, a currency sign.
_FORM_CONNECTOR = re.compile(r"[\s.…·•:$€£_*\-–—]*")
_FORM_LABEL = re.compile(r"[^\W\d_]{2}")
# A label this many lines or more from its value in the content stream was
# written in another pass over the page, not beside it.
_STRANDED_DISTANCE = 5


# A page's drawn rules: vertical {x: [[y0, y1], ...]}, horizontal {y: [[x0, x1], ...]}.
_Rules = tuple[dict[float, list[list[float]]], dict[float, list[list[float]]]]


def _is_form_value(text: str) -> bool:
    text = text.strip()
    return bool(
        _NUMERIC_CELL.fullmatch(text) or _FORM_DATE.fullmatch(text) or _FORM_ID.fullmatch(text)
    )


def _page_lines(page: Page) -> list[dict]:
    """The page's text lines in content-stream order, with their boxes."""
    import pymupdf

    lines: list[dict] = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT).get("blocks", []):
        for line in block.get("lines", []):
            text = "".join(span.get("text", "") for span in line.get("spans", []))
            if not text.strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            lines.append({
                "text": text, "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                "yc": (y0 + y1) / 2, "h": max(y1 - y0, 1.0),
            })
    return lines


def _bands(lines: list[dict], ids: list[int] | None = None) -> list[list[int]]:
    """Indices of ``lines`` (or of the subset ``ids``) grouped into visual
    rows by vertical centre, top to bottom."""
    bands: list[list[int]] = []
    order = range(len(lines)) if ids is None else ids
    for idx in sorted(order, key=lambda i: lines[i]["yc"]):
        ln = lines[idx]
        if bands:
            ref = lines[bands[-1][0]]
            if abs(ln["yc"] - ref["yc"]) <= 0.5 * min(ln["h"], ref["h"]):
                bands[-1].append(idx)
                continue
        bands.append([idx])
    return bands


def _same_row(a: dict, b: dict) -> bool:
    overlap: float = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
    least: float = min(a["h"], b["h"])
    return overlap >= 0.5 * least


def _value_links(lines: list[dict]) -> list[tuple[int, int, bool]]:
    """(left, value, left is a label) line indices: each value with the
    nearest text to its left on its row, past leader dots and currency
    signs — its label, the row's item letter, or the number before it."""
    from bisect import bisect_left, bisect_right

    links: list[tuple[int, int, bool]] = []
    # Only lines whose vertical extent overlaps a value's can share its row
    # (_same_row needs a positive overlap), so each value looks at the lines
    # starting within the page's tallest line above it rather than at every
    # line: a dense numeric page has thousands of value cells.
    by_top = sorted(range(len(lines)), key=lambda i: lines[i]["y0"])
    tops = [lines[i]["y0"] for i in by_top]
    tallest = max((ln["y1"] - ln["y0"] for ln in lines), default=0.0)
    for idx, ln in enumerate(lines):
        if not _is_form_value(ln["text"]):
            continue
        near = by_top[bisect_left(tops, ln["y0"] - tallest):bisect_right(tops, ln["y1"])]
        left = [
            i for i in sorted(near)
            if i != idx and lines[i]["x1"] <= ln["x0"] + 1 and _same_row(lines[i], ln)
        ]
        for i in sorted(left, key=lambda i: -lines[i]["x1"]):
            text = lines[i]["text"]
            if _FORM_CONNECTOR.fullmatch(text):
                continue
            links.append((i, idx, bool(_FORM_LABEL.search(text)) and not _is_form_value(text)))
            break
    return links


def _drawn_rules(page: Page) -> _Rules:
    """The page's drawn vertical and horizontal rules — form cell borders —
    as {x: [[y0, y1], …]} and {y: [[x0, x1], …]}, collinear pieces merged."""
    vertical: list[tuple[float, float, float]] = []
    horizontal: list[tuple[float, float, float]] = []

    def add_rect(r: Any) -> None:
        # Rules are often drawn as runs of thin filled slivers.
        if r.width <= 2 and r.height > r.width:
            vertical.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
        elif r.height <= 2 and r.width > r.height:
            horizontal.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
        elif r.width > 2 and r.height > 2:
            vertical.extend([(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)])
            horizontal.extend([(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)])

    for path in page.get_drawings():
        for item in path.get("items", []):
            if item[0] == "l":
                p, q = item[1], item[2]
                if abs(p.x - q.x) <= 1 and abs(p.y - q.y) >= 3:
                    vertical.append(((p.x + q.x) / 2, min(p.y, q.y), max(p.y, q.y)))
                elif abs(p.y - q.y) <= 1 and abs(p.x - q.x) >= 3:
                    horizontal.append(((p.y + q.y) / 2, min(p.x, q.x), max(p.x, q.x)))
            elif item[0] == "re":
                add_rect(item[1])
            elif item[0] == "qu":
                add_rect(item[1].rect)

    def merge(segments: list[tuple[float, float, float]]) -> dict[float, list[list[float]]]:
        groups: dict[float, list[tuple[float, float]]] = {}
        for at, lo, hi in sorted(segments):
            key = next((k for k in groups if abs(k - at) <= 1), at)
            groups.setdefault(key, []).append((lo, hi))
        merged: dict[float, list[list[float]]] = {}
        for key, pieces in groups.items():
            spans: list[list[float]] = []
            for lo, hi in sorted(pieces):
                if spans and lo <= spans[-1][1] + 2:
                    spans[-1][1] = max(spans[-1][1], hi)
                else:
                    spans.append([lo, hi])
            merged[key] = spans
        return merged

    return merge(vertical), merge(horizontal)


def _rule_spans(spans: list[list[float]], lo: float, hi: float) -> bool:
    return any(a <= lo + 2 and b >= hi - 2 for a, b in spans)


def _visual_reading(
    lines: list[dict], links: list[tuple[int, int, bool]], rules: _Rules, ids: list[int], out: list[str],
    depth: int = 0,
) -> None:
    """Append the lines ``ids`` to ``out`` in visual order: split at drawn
    rules that run the full width (sections, table rows) or height (columns)
    of the region, then at blank rows; a row's cells go left to right,
    tab-separated. A rule between a value and what stands to its left — its
    label, its row's item letter, the figure before it — is not a column
    boundary: the label box and the value box of one form row are one row."""
    vertical, horizontal = rules
    if len(ids) > 1 and depth < 50 and len(_bands(lines, ids)) > 1:
        x0 = min(lines[i]["x0"] for i in ids)
        x1 = max(lines[i]["x1"] for i in ids)
        y0 = min(lines[i]["y0"] for i in ids)
        y1 = max(lines[i]["y1"] for i in ids)
        inside = set(ids)

        def column_cut(x: float) -> bool:
            return (
                x0 < x < x1
                and _rule_spans(vertical[x], y0, y1)
                and not any(lines[i]["x0"] < x - 1 and lines[i]["x1"] > x + 1 for i in ids)
                and not any(
                    left in inside and val in inside
                    and lines[left]["x1"] <= x + 1 and lines[val]["x0"] >= x - 1
                    for left, val, _ in links
                )
            )

        def section_cut(y: float) -> bool:
            return (
                y0 < y < y1
                and _rule_spans(horizontal[y], x0, x1)
                and not any(lines[i]["y0"] < y - 1 and lines[i]["y1"] > y + 1 for i in ids)
            )

        for cuts, centre in (
            (sorted(y for y in horizontal if section_cut(y)), lambda i: lines[i]["yc"]),
            (sorted(x for x in vertical if column_cut(x)), lambda i: (lines[i]["x0"] + lines[i]["x1"]) / 2),
        ):
            if not cuts:
                continue
            groups: list[list[int]] = [[] for _ in range(len(cuts) + 1)]
            for i in ids:
                groups[sum(centre(i) > c for c in cuts)].append(i)
            groups = [g for g in groups if g]
            if len(groups) > 1:
                for g in groups:
                    _visual_reading(lines, links, rules, g, out, depth + 1)
                return

        # Blank rows between lines.
        rows: list[list[int]] = []
        bottom: float | None = None
        for i in sorted(ids, key=lambda i: lines[i]["y0"]):
            if bottom is None or lines[i]["y0"] > bottom - 0.5:
                rows.append([])
                bottom = lines[i]["y1"]
            rows[-1].append(i)
            bottom = max(bottom, lines[i]["y1"])
        if len(rows) > 1:
            for r in rows:
                _visual_reading(lines, links, rules, r, out, depth + 1)
            return

    for band in _bands(lines, ids):
        cells = sorted(band, key=lambda i: lines[i]["x0"])
        out.append("\t".join(lines[i]["text"].strip() for i in cells))


def _form_page_reading(page: Page, lines: list[dict] | None = None) -> tuple[str, list[tuple[str, str]]] | None:
    """A form page's text in visual order, with its (label, value) texts.

    Forms such as a federal Notice of Award are often written in passes —
    every label, then every figure — so the text layer, PyMuPDF's and
    pdf-inspector's alike, lists "Supplies" and "Travel" in one block and
    "1,000.00" and "3,566.00" in another, out of order: extraction swapped
    Travel and Supplies on every run, and read Total Direct Costs from the
    award total. On such a page the reading is rebuilt from where the text
    sits instead, so each label and its value share a line. None — the page
    is left as read — unless at least three values, and at least half of
    those beside a label, are that far from their label in the stream.
    """
    if lines is None:
        lines = _page_lines(page)
    if not lines:
        return None
    links = _value_links(lines)
    pairs = [(lab, val) for lab, val, is_label in links if is_label]
    stranded = sum(1 for lab, val in pairs if abs(lab - val) >= _STRANDED_DISTANCE)
    if stranded < 3 or stranded * 2 < len(pairs):
        return None
    try:
        rules = _drawn_rules(page)
    except Exception as e:  # noqa: BLE001 — without rules the rows still hold
        logger.warning("Could not read the drawings of page %s: %s", getattr(page, "number", "?"), e)
        rules = ({}, {})
    out: list[str] = []
    _visual_reading(lines, links, rules, list(range(len(lines))), out)
    texts = [(lines[lab]["text"].strip(), lines[val]["text"].strip()) for lab, val in pairs]
    return "\n".join(out) + "\n", texts


def _page_text_with_table_rows(page: Page, lines: list[dict] | None = None) -> str:
    """PyMuPDF's page text, with each table row kept on one line.

    ``get_text("text")`` emits a borderless table one cell per line, so the
    column headers end up far above the numbers and a row label is followed by
    its first number — the leftmost column. Asked for "Total Revenue Actuals
    Fiscal YTD" from a report laid out Current Month | Fiscal YTD | …, the
    model read ``Total Revenue Actuals`` / ``35,767`` and returned the current
    month; the fiscal YTD figure was four lines further down (support ticket).
    This is the fallback reader, so it serves whatever misses the pdf-inspector
    fast path (which already renders tables as Markdown) and gets no OCR text.

    Lines sharing a baseline are joined, left to right with tabs between cells,
    when they look like a table row: three or more cells, at least two of them
    numbers. The line directly above a table's first row is joined the same way
    when it has three or more cells, since that is its column header. Tabs,
    not pipes, because quote verification and the hidden-text scrub both
    collapse whitespace: a quote copied from the old one-cell-per-line text
    still matches. A page with fewer than two such rows is returned exactly as
    ``get_text("text")`` gives it, so prose and multi-column articles are
    untouched — unless it is a form whose labels and values the stream keeps
    apart, which is read in visual order instead (``_form_page_reading``).
    """
    plain: str = page.get_text("text")
    if lines is None:
        lines = _page_lines(page)
    if not lines:
        return plain
    form = _form_page_reading(page, lines)
    if form is not None:
        return form[0]

    bands = _bands(lines)

    def cells(band: list[int]) -> list[dict]:
        return sorted((lines[i] for i in band), key=lambda ln: ln["x0"])

    is_row = [
        len(band) >= 3 and sum(_is_numeric_cell(lines[i]["text"]) for i in band) >= 2
        for band in bands
    ]
    if sum(is_row) < 2:
        return plain

    joined = list(is_row)
    table_left = min(lines[i]["x0"] for b, band in enumerate(bands) if is_row[b] for i in band)
    header_prefix: dict[int, str] = {}
    for b in range(1, len(bands)):
        if is_row[b] and not is_row[b - 1] and len(bands[b - 1]) >= 3:
            joined[b - 1] = True
            # A header over a label column has no cell above the labels; an
            # empty leading cell keeps its titles over the right numbers.
            if cells(bands[b - 1])[0]["x0"] > table_left + 10:
                header_prefix[b - 1] = "\t"

    band_of = {i: b for b, band in enumerate(bands) for i in band}
    out: list[str] = []
    emitted: set[int] = set()

    def emit(b: int) -> None:
        emitted.add(b)
        out.append(header_prefix.get(b, "") + "\t".join(c["text"].strip() for c in cells(bands[b])))

    for idx, ln in enumerate(lines):
        b = band_of[idx]
        if not joined[b]:
            out.append(ln["text"])
        elif b not in emitted:
            # A content stream written column by column reaches the rows'
            # label column before the header cells: the header goes first.
            if b > 0 and joined[b - 1] and not is_row[b - 1] and (b - 1) not in emitted:
                emit(b - 1)
            emit(b)
    return "\n".join(out) + "\n"


def _pymupdf_page_text(page: Page, lines: list[dict] | None = None) -> str:
    """One page's text layer via PyMuPDF, with any filled form fields.
    ``lines``, when given, are the page's ``_page_lines``."""
    page_text = _page_text_with_table_rows(page, lines)
    field_lines: list[str] = []
    for widget in page.widgets() or []:
        value = (widget.field_value or "").strip()
        if not value:
            continue
        label = (widget.field_label or widget.field_name or "").strip()
        field_lines.append(f"- {label}: {value}" if label else f"- {value}")
    if field_lines:
        page_text = (page_text or "") + "\n[Form fields]\n" + "\n".join(field_lines)
    return page_text or ""


def _rendered_page_has_ink(page: Page, *, scanned: bool) -> bool:
    """Preserve ink, ignoring a few isolated light specks on scanned paper."""
    import pymupdf

    pix = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
    samples = pix.samples
    if not scanned:
        return _INK_PIXELS.search(samples) is not None
    # At the default 72 dpi even a small letter produces a cluster. Keep any
    # dark mark or substantial amount of ink. Only examine the neighborhood
    # of a few faint pixels on an otherwise white scan.
    specks: list[tuple[int, int]] = []
    for match in _INK_PIXELS.finditer(samples):
        if samples[match.start()] < 160 or len(specks) >= 48:
            return True
        specks.append(divmod(match.start(), pix.width))
    return any(
        sum(abs(y - other_y) <= 4 and abs(x - other_x) <= 4 for other_y, other_x in specks) >= 7
        for y, x in specks
    )


def _page_has_unread_content(page: Page, text: str) -> bool:
    """True when ``page`` shows content that its reading ``text`` does not hold.

    A page left out of the text used to vanish without a trace: the document
    was stored as complete while the viewer showed every page (support
    ticket: a budget ledger's totals page missing from a 2-page PDF). Blank
    pages are not content; pictures and ink are. Never raises — a page that
    cannot be inspected is not reported, as before.
    """
    import pymupdf

    try:
        stripped = (text or "").strip()
        if len(stripped) >= _UNREAD_PAGE_MAX_CHARS:
            return False
        area = abs(page.rect) or 1.0
        covered = 0.0
        for info in page.get_image_info() or []:
            bbox = info.get("bbox")
            if bbox:
                covered += abs(pymupdf.Rect(bbox) & page.rect)
        scanned = covered / area >= _UNREAD_PAGE_IMAGE_COVERAGE
        if stripped:
            # A short page of real text with no picture over it is just short.
            return scanned
        # Not page.get_images(): it lists every image in the page's resources,
        # including shared ones the page never draws, so a blank page in such a
        # PDF would be flagged. Drawn images show up as ink below.
        return _rendered_page_has_ink(page, scanned=scanned)
    except Exception as e:  # noqa: BLE001 — a coverage check must never fail a read
        logger.warning(
            "Could not check page %s for unread content: %s", getattr(page, "number", "?"), e,
        )
        return False


def _pymupdf_extract_with_pages(pdf_path: str, report: dict | None = None) -> tuple[str, list[dict]]:
    """Extract PDF text via PyMuPDF, returning text plus per-page char offsets.

    Markers are ``[{"char_offset": int, "kind": "page", "value": page_number}]``
    one per page of the source PDF. Used by ``extract_text_with_markers`` so
    chunks can be tagged with their source page for citations.

    PyMuPDF preserves reading order in multi-column layouts and exposes form
    field values that PyPDF2 misses (NIH biosketches, NSF Current & Pending
    forms, etc. are common research-admin uploads).

    ``report``, when given, receives ``unread_pages`` — 1-indexed pages that
    show content this reading does not hold (an image of a page with no text
    layer). Those pages are missing from the text, and the task warns so.
    """
    import pymupdf

    parts: list[str] = []
    markers: list[dict] = []
    cursor = 0

    try:
        doc = pymupdf.open(pdf_path)
    except pymupdf.FileNotFoundError as e:
        # PyMuPDF's FileNotFoundError is its own class (a RuntimeError), not
        # the builtin, so ``except FileNotFoundError`` upstream — the task
        # layer's "file vanished mid-processing, warn don't page" handler and
        # extract_text_from_file's — silently never matched it. Re-raise as
        # the builtin so a missing file looks like a missing file everywhere.
        raise FileNotFoundError(str(e)) from e

    unread: list[int] = []
    with doc:
        for i in range(1, len(doc) + 1):
            page = doc.load_page(i - 1)
            page_text = _pymupdf_page_text(page)
            if _page_has_unread_content(page, page_text):
                unread.append(i)

            if not page_text:
                continue

            # Page marker points at the start of this page's text.
            markers.append({"char_offset": cursor, "kind": "page", "value": i})
            if parts:
                # The "\n" join we add below contributes one character.
                cursor += 1
            parts.append(page_text)
            cursor += len(page_text)

    if unread:
        logger.warning(
            "PDF %s: page(s) %s show content with no readable text — "
            "they are missing from the extracted text", pdf_path, unread,
        )
        if report is not None:
            report["unread_pages"] = unread
    return "\n".join(parts), markers


def ocr_extract_text_from_pdf(
    pdf_path: str, retries: int = 3, report: dict | None = None,
) -> str:
    """Extract text from a PDF using the configured OCR endpoint.

    The request/response contract depends on the configured provider — see
    ``app.services.ocr_client``. Falls back gracefully (returns "") if the OCR
    service is unavailable or misconfigured; callers then use PyMuPDF.

    ``report``, when given, is filled in with what the returned string cannot
    say — notably ``{"partial": True}`` when the converter only managed part of
    the document, and ``{"ocr_skipped": "unconfigured"}`` when no request was
    made at all because this deployment has no working OCR endpoint. Optional
    so existing callers are unaffected.
    """
    # OCR endpoint is stored in the database via admin config (SystemConfig)
    from app.services import ocr_client
    from app.tasks import get_sync_db
    from app.utils.encryption import decrypt_value
    db = get_sync_db()
    cfg = db.system_config.find_one({}) or {}
    ocr_endpoint = cfg.get("ocr_endpoint", "")
    raw_api_key = cfg.get("ocr_api_key", "")
    ocr_api_key = decrypt_value(raw_api_key)
    provider = ocr_client.normalize_provider(cfg.get("ocr_provider"))
    options = cfg.get("ocr_options") or {}
    use_async = bool(cfg.get("ocr_async"))
    timeout = float(cfg.get("ocr_timeout_seconds") or ocr_client.DEFAULT_OCR_TIMEOUT)

    if not ocr_endpoint:
        logger.warning("OCR_ENDPOINT not configured — skipping OCR for %s", pdf_path)
        if report is not None:
            report["ocr_skipped"] = "unconfigured"
        return ""

    # If decrypt_value returned the raw 'enc:' ciphertext, CONFIG_ENCRYPTION_KEY
    # is missing or wrong in this process (commonly the Celery worker env).
    if ocr_api_key.startswith("enc:"):
        logger.error(
            "OCR api key could not be decrypted — CONFIG_ENCRYPTION_KEY missing "
            "or mismatched in this worker. Fix the env var and restart Celery."
        )
        if report is not None:
            report["ocr_skipped"] = "unconfigured"
        return ""

    logger.info(
        "Extracting text with OCR: provider=%s endpoint=%s async=%s key_set=%s "
        "key_len=%d file=%s",
        provider, ocr_endpoint, use_async, bool(ocr_api_key), len(ocr_api_key), pdf_path,
    )

    headers = {}
    if ocr_api_key:
        headers["Authorization"] = f"Bearer {ocr_api_key}"

    import time as _time

    import httpx
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with httpx.Client(timeout=timeout) as client:
                text = ocr_client.convert(
                    client,
                    pdf_path=pdf_path,
                    endpoint=ocr_endpoint,
                    headers=headers,
                    provider=provider,
                    options=options,
                    use_async=use_async,
                    report=report,
                )
            # The garbled-layer gate needs a positive "OCR looked at the
            # pages" signal: every other way out of this function — never
            # configured, undecryptable key, a permanent 4xx after the
            # attempts ran out — also returns "" and must not be mistaken
            # for a verdict on the document.
            if report is not None:
                report["ocr_completed"] = True
            return text
        except ocr_client.OcrRequestError as e:
            last_error = e
            logger.warning(
                "OCR attempt %d failed against %s: %s — body: %s",
                attempt + 1, ocr_endpoint, e, e.body,
            )
        except Exception as e:
            last_error = e
            logger.warning("OCR attempt %d raised: %s", attempt + 1, e)
        if not ocr_client.is_retryable(last_error):
            # Nothing another attempt can fix — stop burning attempts and let
            # the caller degrade to PyMuPDF.
            break
        if attempt < retries - 1:
            wait = getattr(last_error, "retry_after", None)
            _time.sleep(wait if wait is not None else 2 ** attempt)

    # These three attempts span about 3 seconds, which is a network blip, not an
    # outage. When the failure looks transient, raise so the task layer's own
    # backoff (minutes, not seconds) gets a turn — returning "" here is what
    # made a brief OCR outage indistinguishable from a document that genuinely
    # has no text. See #633.
    if last_error is not None and ocr_client.is_retryable(last_error):
        logger.warning(
            "OCR unavailable after %d attempts for %s; deferring to task retry",
            retries, pdf_path,
        )
        raise ocr_client.OcrUnavailableError(
            f"OCR service did not respond after {retries} attempts: {last_error}",
            retry_after=getattr(last_error, "retry_after", None),
        )

    # A permanent failure (or no OCR configured at all) is a handled
    # degradation — the caller falls back to PyMuPDF — so log at warning, not
    # error, and don't page Sentry on every attempt-exhaustion.
    logger.warning("OCR failed after %d attempts for %s", retries, pdf_path)
    return ""


def _apply_percent_format(value: object, number_format: object) -> object:
    """Render a percent-formatted number the way the sheet shows it.

    Excel stores 47.5% as 0.475 and carries the "%" in the cell's display
    format, which the text extraction dropped — so a fringe rate the sheet
    shows as "47.5%" reached the model as "0.475", a different number by two
    orders of magnitude. Currency and thousands separators are deliberately
    NOT reconstructed: "$150,000" and "150000" are the same quantity, and
    stripping the symbols keeps the value machine-readable.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value
    if not isinstance(number_format, str) or not _has_percent_operator(number_format):
        return value
    scaled = value * 100
    # 10 places, not 4: a rate displayed to more than four decimals was being
    # silently rounded, and a genuinely tiny one (1e-7) collapsed to "0%" —
    # a real value reaching the model as zero.
    text = f"{scaled:.10f}".rstrip("0").rstrip(".")
    return f"{text or '0'}%"


def _has_percent_operator(number_format: str) -> bool:
    """Whether a `%` in the format is Excel's scale-by-100 operator.

    A `%` inside quotes or after a backslash is a literal suffix: `0"%"` and
    `0.0" %"` mean "show a percent sign", and such cells already hold 47.5,
    not 0.475. Treating those as the operator multiplied them by 100 — the
    same two-orders-of-magnitude error this function exists to prevent, in
    the other direction.
    """
    in_quotes = False
    i = 0
    while i < len(number_format):
        ch = number_format[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "%" and not in_quotes:
            return True
        i += 1
    return False


def _stringify_cell_value(value: object) -> str:
    """Render an openpyxl cell value as a plain display string."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        rounded = round(value, 4)
        text = f"{rounded:.4f}".rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def _format_xlsx_cell(value: object) -> str:
    """Render an openpyxl cell value as a pipe-table-safe string."""
    text = _stringify_cell_value(value)
    if not text:
        return ""
    return text.replace("\\", "\\\\").replace("|", r"\|").replace("\n", " ").strip()


def _evaluate_xlsx_formulas(xlsx_path: str) -> dict[tuple[str, str], object]:
    """Compute formula results with the `formulas` library.

    Returns a {(sheet_name_upper, coordinate_upper): value} map. Empty on
    failure — callers fall back to formula text.
    """
    try:
        import formulas
    except ImportError:
        return {}

    try:
        model = formulas.ExcelModel().loads(xlsx_path).finish()
        solution = model.calculate()
    except Exception as e:
        logger.warning("formulas evaluation failed for %s: %s", xlsx_path, e)
        return {}

    result: dict[tuple[str, str], object] = {}
    for key, cell in solution.items():
        # Keys look like: "'[file.xlsx]SHEETNAME'!A1" or with ranges "...!A1:B2"
        try:
            sheet_part, coord = key.split("!", 1)
            if ":" in coord:
                continue  # skip range entries
            sheet_name = sheet_part.split("]", 1)[1].rstrip("'").upper()
        except Exception:
            continue

        value = cell.value if hasattr(cell, "value") else cell
        try:
            if hasattr(value, "tolist"):
                unwrapped = value.tolist()
                while isinstance(unwrapped, list) and len(unwrapped) == 1:
                    unwrapped = unwrapped[0]
                value = unwrapped
        except Exception:
            pass

        # `formulas` returns its own error sentinels for #DIV/0 etc.
        type_name = type(value).__name__
        if type_name in {"XlError", "Empty"}:
            continue

        result[(sheet_name, coord.upper())] = value

    return result


# A zip that openpyxl refuses is often a different file under an .xlsx name.
# Matched against the content types of the package's main parts (its
# ``Override`` entries — never ``Default`` extension entries, which a real
# workbook carries for any embedded Word or PowerPoint object) or an
# OpenDocument package's "mimetype" member; first match wins.
_MISNAMED_PACKAGES = (
    (("ms-excel.sheet.binary.macroenabled.main",), "an Excel Binary Workbook (.xlsb)",
     "Open it in Excel, use Save As → Excel Workbook (.xlsx), and upload that."),
    (("wordprocessingml.document.main", "wordprocessingml.template.main"), "a Word document",
     "Rename it to .docx and upload it again."),
    (("presentationml.presentation.main", "presentationml.slideshow.main",
      "presentationml.template.main"), "a PowerPoint presentation",
     "Rename it to .pptx and upload it again."),
    (("application/vnd.oasis.opendocument.spreadsheet",), "an OpenDocument spreadsheet (.ods)",
     "Open it in Excel or LibreOffice, save it as .xlsx, and upload that."),
)

_OVERRIDE_CONTENT_TYPE = re.compile(r"<Override\b[^>]*\bContentType=\"([^\"]+)\"", re.IGNORECASE)


def _no_workbook_in_package(exc: BaseException) -> bool:
    """openpyxl found no workbook at all — not a workbook it failed to parse."""
    text = str(exc)
    return "no valid workbook part" in text or "[Content_Types].xml" in text


def _describe_misnamed_xlsx(xlsx_path: str) -> str | None:
    """A user-facing message when an .xlsx is really another kind of package.

    None when the file isn't a readable zip or declares nothing recognizable.
    Only meaningful once openpyxl has reported there is no workbook in it.
    """
    import zipfile

    try:
        with zipfile.ZipFile(xlsx_path) as zf:
            names = set(zf.namelist())
            declared: list[str] = []
            if "[Content_Types].xml" in names:
                manifest = zf.read("[Content_Types].xml").decode("utf-8", "replace")
                declared += _OVERRIDE_CONTENT_TYPE.findall(manifest)
            if "mimetype" in names:
                declared.append(zf.read("mimetype").decode("utf-8", "replace").strip())
    except (zipfile.BadZipFile, OSError, KeyError):
        return None
    declared = [d.lower() for d in declared]
    for markers, what, remedy in _MISNAMED_PACKAGES:
        if any(m in d for m in markers for d in declared):
            return f"This file is {what} saved with an .xlsx extension, so it can't be read as an Excel workbook. {remedy}"
    return None


_DAMAGED_WORKBOOK_REMEDY = (
    "If Excel can open it, use Save As → Excel Workbook (.xlsx) to save a "
    "clean copy and upload that; otherwise get a fresh copy from wherever it "
    "came from."
)


class _EntityDeclared(Exception):
    """An XML part declares an entity, which no Excel-written workbook does."""


def _xml_part_well_formed(stream: IO[bytes]) -> bool:
    """Whether one package part is well-formed XML, checked as a stream.

    Plain expat with no content handlers: nothing is kept, so a valid
    workbook's large sheet parts cost no memory here (an ElementTree
    ``iterparse`` keeps every element under the root, which on upload meant
    holding a whole sheet as a tree in the web process). Entity declarations
    are refused the way defusedxml refuses them, and counted as not readable.
    """
    import xml.parsers.expat as expat

    def refuse(*_args: object) -> NoReturn:
        raise _EntityDeclared()

    parser = expat.ParserCreate()
    parser.EntityDeclHandler = refuse
    parser.UnparsedEntityDeclHandler = refuse
    parser.ExternalEntityRefHandler = refuse
    try:
        parser.ParseFile(stream)
    except (expat.ExpatError, _EntityDeclared):
        return False
    return True


def describe_damaged_workbook(source: str | os.PathLike[str] | IO[bytes]) -> str | None:
    """A user-facing message when an .xlsx package is physically damaged.

    ``source`` is a path or a binary file object. Damaged means provably
    broken bytes, not "openpyxl refused it": the zip can't be opened, a member
    fails its checksum, or an XML part is not well-formed (a truncated or
    corrupted download). A valid workbook that openpyxl merely can't handle is
    not damaged, so it keeps its retry. None when nothing is wrong.
    """
    import zipfile
    import zlib

    def damaged(detail: str) -> str:
        return f"This workbook is damaged — {detail} — so it can't be read. {_DAMAGED_WORKBOOK_REMEDY}"

    try:
        with zipfile.ZipFile(source) as zf:
            bad_member = zf.testzip()
            if bad_member:
                return damaged(f"part of its contents ({bad_member}) is corrupted")
            for name in zf.namelist():
                if not name.lower().endswith((".xml", ".rels")):
                    continue
                with zf.open(name) as part:
                    if not _xml_part_well_formed(part):
                        return damaged(f"part of its contents ({name}) is cut off or corrupted")
    except (zipfile.BadZipFile, EOFError, zlib.error):
        # Only signals of broken bytes. A missing or unreadable path is not a
        # verdict on the file, so OSError propagates to the caller's handling.
        return damaged("the file is cut off or is not a complete Excel file")
    return None


def _xlsx_worksheet_pairs(wb_values: Any, wb_formulas: Any) -> Iterator[tuple[str, Any, Any]]:
    """Yield ``(name, values_sheet, formulas_sheet)`` for each cell-bearing sheet.

    A workbook's ``sheetnames`` also lists chartsheets (a tab that is only a
    chart). Those have no cells and none of the worksheet API, so treating
    every name as a worksheet failed the whole workbook with "'Chartsheet'
    object has no attribute 'max_row'". ``worksheets`` leaves them out.
    """
    for ws_v in wb_values.worksheets:
        yield ws_v.title, ws_v, wb_formulas[ws_v.title]


def _xlsx_has_uncached_formulas(wb_values: Any, wb_formulas: Any) -> bool:
    """True when any formula cell has no cached value, so the engine must run.

    The sheet's dimensions are read once, before the loops. openpyxl does not
    cache ``max_row`` / ``max_column``: each read scans every cell in the
    sheet, so reading ``max_column`` once per row made this scan quadratic in
    sheet size (a 4,000 x 30 sheet took a minute, 20,000 rows never finished).
    """
    for _sheet_name, ws_v, ws_f in _xlsx_worksheet_pairs(wb_values, wb_formulas):
        max_row = ws_v.max_row or 0
        max_col = ws_v.max_column or 0
        for r in range(1, max_row + 1):
            for c in range(1, max_col + 1):
                if ws_v.cell(row=r, column=c).value is None:
                    fv = ws_f.cell(row=r, column=c).value
                    if isinstance(fv, str) and fv.startswith("="):
                        return True
    return False


def extract_text_from_xlsx(xlsx_path: str) -> str:
    """Extract every visible and hidden sheet from an .xlsx workbook.

    Why this exists: MarkItDown (pandas under the hood) silently drops
    cells that have a formula but no cached calculated value. Workbooks
    saved by Google Sheets or headless LibreOffice commonly land in that
    state, so entire budget columns come through as blank. This walker
    uses openpyxl directly, prefers cached values, evaluates missing
    formulas with the `formulas` library when available, and falls back
    to formula text as a last resort.
    """
    import openpyxl

    try:
        wb_values = openpyxl.load_workbook(xlsx_path, data_only=True)
        wb_formulas = openpyxl.load_workbook(xlsx_path, data_only=False)
    except Exception as e:
        # MarkItDown reads .xlsx through openpyxl too, so for a file that is
        # not an Excel workbook at all the fallback only fails again — with
        # "File conversion failed after 1 attempts: - XlsxConverter threw
        # OSError …" as the message the user saw (Sentry 7598762528). Say
        # what the file is instead.
        # Only when there is no workbook at all: a real workbook that openpyxl
        # fails to parse for any other reason still falls back to MarkItDown.
        misnamed = _describe_misnamed_xlsx(xlsx_path) if _no_workbook_in_package(e) else None
        if misnamed:
            raise UnreadableFileError(misnamed) from e
        if "no valid workbook part" in str(e):
            raise UnreadableFileError(
                "This .xlsx file contains no Excel workbook. It may be damaged, "
                "or a different kind of file renamed to .xlsx. Open it in Excel, "
                "use Save As → Excel Workbook (.xlsx), and upload that."
            ) from e
        # A damaged package fails MarkItDown the same way (it reads through
        # openpyxl too), and its "File conversion failed" is no use to anyone.
        try:
            damaged = describe_damaged_workbook(xlsx_path)
        except OSError:
            damaged = None
        if damaged:
            raise UnreadableFileError(damaged) from e
        logger.warning(
            "openpyxl failed on %s (%s) — falling back to MarkItDown", xlsx_path, e
        )
        return convert_to_markdown(xlsx_path, keep_data_uris=False)

    # Only run the formula engine if we actually need it (any uncached formulas).
    needs_eval = _xlsx_has_uncached_formulas(wb_values, wb_formulas)

    computed = _evaluate_xlsx_formulas(xlsx_path) if needs_eval else {}

    out: list[str] = []

    for sheet_name, ws_v, ws_f in _xlsx_worksheet_pairs(wb_values, wb_formulas):
        max_row = ws_v.max_row or 0
        max_col = ws_v.max_column or 0
        if max_row == 0 or max_col == 0:
            continue

        sheet_key = sheet_name.upper()
        grid: list[list[object]] = []
        for r in range(1, max_row + 1):
            row: list[object] = []
            for c in range(1, max_col + 1):
                cell_v = ws_v.cell(row=r, column=c)
                cached = cell_v.value
                formula = ws_f.cell(row=r, column=c).value
                if cached is None and isinstance(formula, str) and formula.startswith("="):
                    coord = cell_v.coordinate.upper()
                    evaluated = computed.get((sheet_key, coord))
                    value = evaluated if evaluated is not None else formula
                else:
                    value = cached
                row.append(_apply_percent_format(value, cell_v.number_format))
            grid.append(row)

        # Spread a merged range's value across every cell it covers. openpyxl
        # stores it only in the top-left cell, so a "TOTAL DIRECT COSTS"
        # header merged across B2:E2 arrived as one labelled cell followed by
        # blanks — the columns under it read as unlabelled. The merge is still
        # listed in the extras below; this makes the grid itself readable.
        for rng in ws_v.merged_cells.ranges:
            anchor = grid[rng.min_row - 1][rng.min_col - 1] if (
                rng.min_row - 1 < len(grid) and rng.min_col - 1 < max_col
            ) else None
            if anchor in (None, ""):
                continue
            # Labels only. Spreading a merged NUMBER invents quantities: a
            # total of 485,000 merged across B10:E10 would render four times
            # and a model summing the row reads 1,940,000 — worse than the
            # unlabelled columns this fix exists to correct.
            if isinstance(anchor, (int, float)) and not isinstance(anchor, bool):
                continue
            for r in range(rng.min_row, min(rng.max_row, max_row) + 1):
                for c in range(rng.min_col, min(rng.max_col, max_col) + 1):
                    if grid[r - 1][c - 1] in (None, ""):
                        grid[r - 1][c - 1] = anchor

        kept_rows = [row for row in grid if any(v not in (None, "") for v in row)]
        if not kept_rows:
            continue

        keep_col = [
            any(row[c] not in (None, "") for row in kept_rows) for c in range(max_col)
        ]
        trimmed = [[row[c] for c, keep in enumerate(keep_col) if keep] for row in kept_rows]

        header = [f"## {sheet_name}"]
        if ws_v.sheet_state != "visible":
            header.append(f"_(sheet is {ws_v.sheet_state})_")
        out.append("\n".join(header))

        lines = ["| " + " | ".join(_format_xlsx_cell(v) for v in row) + " |" for row in trimmed]
        if len(lines) > 1:
            sep = "| " + " | ".join("---" for _ in trimmed[0]) + " |"
            lines.insert(1, sep)
        out.append("\n".join(lines))

        extras: list[str] = []
        merged = list(ws_v.merged_cells.ranges)
        if merged:
            extras.append(f"_Merged ranges: {', '.join(str(r) for r in merged)}_")

        hidden_rows = [
            r for r in range(1, max_row + 1) if ws_v.row_dimensions[r].hidden
        ]
        hidden_cols = [
            col for col, dim in ws_v.column_dimensions.items() if dim.hidden
        ]
        if hidden_rows:
            extras.append(f"_Hidden rows: {hidden_rows}_")
        if hidden_cols:
            extras.append(f"_Hidden columns: {hidden_cols}_")

        comments = []
        for comment_row in ws_v.iter_rows():
            for cell in comment_row:
                if cell.comment and cell.comment.text:
                    text = cell.comment.text.strip()
                    if len(text) > MAX_XLSX_COMMENT_LEN:
                        text = text[:MAX_XLSX_COMMENT_LEN] + "…"
                    comments.append((cell.coordinate, text))
        if comments:
            extras.append("_Cell comments:_")
            extras.extend(f"- {coord}: {text}" for coord, text in comments)

        if extras:
            out.append("\n".join(extras))

    defined = list(wb_formulas.defined_names)
    if defined:
        block = ["## Defined names"]
        for name in defined:
            try:
                value = wb_formulas.defined_names[name].value
            except Exception:
                value = "?"
            block.append(f"- {name}: {value}")
        out.append("\n".join(block))

    return "\n\n".join(out).strip()


def extract_sheet_json_from_xlsx(xlsx_path: str) -> dict:
    """Render an .xlsx workbook as JSON sheets for the document viewer.

    Mirrors extract_text_from_xlsx's evaluation strategy so the viewer
    and OCR agree on formula results: prefer Excel-cached values, then
    fall back to the `formulas` library, then to the formula text.
    """
    import openpyxl

    try:
        wb_values = openpyxl.load_workbook(xlsx_path, data_only=True)
        wb_formulas = openpyxl.load_workbook(xlsx_path, data_only=False)
    except Exception as e:
        # Say why there is no preview instead of a bare "not available".
        try:
            damaged = describe_damaged_workbook(xlsx_path)
        except OSError:
            damaged = None
        if damaged:
            raise UnreadableFileError(damaged) from e
        raise

    needs_eval = _xlsx_has_uncached_formulas(wb_values, wb_formulas)

    computed = _evaluate_xlsx_formulas(xlsx_path) if needs_eval else {}

    sheets: list[dict] = []
    for sheet_name, ws_v, ws_f in _xlsx_worksheet_pairs(wb_values, wb_formulas):
        max_row = ws_v.max_row or 0
        max_col = ws_v.max_column or 0
        if max_row == 0 or max_col == 0:
            sheets.append({"name": sheet_name, "headers": [], "rows": [], "hidden": ws_v.sheet_state != "visible"})
            continue

        sheet_key = sheet_name.upper()
        grid: list[list[str]] = []
        for r in range(1, max_row + 1):
            row: list[str] = []
            for c in range(1, max_col + 1):
                cell_v = ws_v.cell(row=r, column=c)
                cached = cell_v.value
                formula = ws_f.cell(row=r, column=c).value
                if cached is None and isinstance(formula, str) and formula.startswith("="):
                    coord = cell_v.coordinate.upper()
                    evaluated = computed.get((sheet_key, coord))
                    row.append(_stringify_cell_value(evaluated if evaluated is not None else formula))
                else:
                    row.append(_stringify_cell_value(cached))
            grid.append(row)

        headers = grid[0] if grid else []
        rows = grid[1:] if len(grid) > 1 else []
        sheets.append({
            "name": sheet_name,
            "headers": headers,
            "rows": rows,
            "hidden": ws_v.sheet_state != "visible",
        })

    return {"sheets": sheets}


def extract_sheet_json_from_csv(csv_path: str) -> dict:
    """Render a .csv as the same sheet JSON shape the viewer expects.

    Parsing moved server-side so the browser stops running a spreadsheet parser
    over untrusted uploads; a CSV needs nothing more than the stdlib to do it.
    Delimiter sniffing covers the semicolon and tab variants Excel emits under
    non-US locales, falling back to a comma when the sample is inconclusive.
    """
    import csv as _csv

    # The gated reader: the previous decode ladder ended in errors="replace",
    # which cannot fail, so a binary named .csv rendered as a mojibake grid.
    try:
        raw = read_text_file(csv_path, "csv")
    except DocumentReadError:
        raise UnreadableFileError(
            "This file is not a text CSV — its contents look binary. Re-save "
            "it as CSV (UTF-8) or upload the original spreadsheet."
        ) from None
    sample = raw[:8192]
    try:
        dialect = _csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except _csv.Error:
        dialect = _csv.excel

    grid = [list(row) for row in _csv.reader(io.StringIO(raw), dialect)]
    width = max((len(r) for r in grid), default=0)
    grid = [r + [""] * (width - len(r)) for r in grid]

    headers = grid[0] if grid else []
    rows = grid[1:] if len(grid) > 1 else []
    return {"sheets": [{
        "name": "Sheet1", "headers": headers, "rows": rows, "hidden": False,
    }]}


def extract_sheet_json_from_xls(xls_path: str) -> dict:
    """Render a legacy binary .xls as the same sheet JSON shape.

    xlrd reads .xls only — it dropped .xlsx years ago — which is why it is a
    much smaller thing to depend on than a general spreadsheet library, and why
    it runs here rather than in a reader's browser.

    .xls has no cached-vs-formula split to reconcile: the format stores
    computed values, so what is read is what Excel last calculated.
    """
    import xlrd

    book = xlrd.open_workbook(xls_path)
    sheets = []
    for ws in book.sheets():
        grid = [
            [_stringify_cell_value(ws.cell_value(r, c)) for c in range(ws.ncols)]
            for r in range(ws.nrows)
        ]
        headers = grid[0] if grid else []
        rows = grid[1:] if len(grid) > 1 else []
        sheets.append({
            "name": ws.name,
            "headers": headers,
            "rows": rows,
            # xlrd exposes visibility as 0 visible / 1 hidden / 2 very hidden.
            "hidden": getattr(ws, "visibility", 0) != 0,
        })
    return {"sheets": sheets}


_DOCX_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx_text_of(element: Element) -> str:
    """Concatenate all <w:t> and <w:delText> descendants of a DOCX element."""
    parts = []
    for tag in ("t", "delText"):
        for node in element.iter(f"{{{_DOCX_W_NS}}}{tag}"):
            if node.text:
                parts.append(node.text)
    return "".join(parts).strip()


def read_docx_markdown(docx_path: str) -> str:
    """Body text of a .docx as markdown — the one reader for every path.

    Upload ingestion used pypandoc (with a silent, unlogged fallback to
    MarkItDown) while chat attachments used MarkItDown only, so the same file
    yielded different text depending on how it entered the system. Both now
    come through here. Note the fallback is not an edge case: the Docker
    image installs no pandoc binary, so on the supported deploy pypandoc
    raises OSError on every call and MarkItDown does all the work — which is
    why a *missing binary* logs at info. Any other pypandoc failure means a
    host that normally converts with pandoc just switched readers for this
    one document (different table/list rendering than its neighbors), which
    is worth a warning.

    ``--track-changes=accept`` is passed explicitly (insertions kept,
    deletions dropped from the body). That is pandoc's documented default,
    but the default was an assumption about whichever pandoc binary a host
    happens to have; struck-through text in a budget must not depend on it.
    Deleted text is not lost — ``extract_docx_extras`` reports it, labeled
    as deleted. MarkItDown's mammoth backend likewise accepts revisions
    (``w:ins`` content is read, ``w:del`` is in its ignored-elements list —
    pinned by test against the installed package).
    """
    try:
        import pypandoc

        body = pypandoc.convert_file(
            docx_path, "markdown", extra_args=["--track-changes=accept"],
        )
    except OSError as e:
        # "No pandoc was found" — the expected state on the Docker deploy.
        logger.info("pandoc not available for %s (%s); reading with MarkItDown", docx_path, e)
        body = None
    except Exception as e:
        logger.warning(
            "pypandoc failed to convert %s (%s); reading with MarkItDown",
            docx_path, e,
        )
        body = None
    if body is None:
        body = convert_to_markdown(docx_path, keep_data_uris=False)
    # Applied on BOTH branches: leaving image refs in only the MarkItDown
    # output would make the same docx read differently on Docker (no pandoc)
    # vs a pandoc host — the per-environment divergence this function exists
    # to kill.
    return remove_images_from_markdown(body)


def extract_docx_extras(docx_path: str) -> str:
    """Pull comments and tracked-change deletions from a .docx file.

    Returns a markdown block to append after the body, or "" if there's
    nothing notable. Research admins live in Word comments during
    proposal review, and pypandoc/MarkItDown both drop them silently.

    Deletions are reported because the body (read with tracked changes
    accepted) no longer contains them — a struck-through dollar figure is
    review history worth seeing, clearly labeled as deleted. Insertions are
    deliberately NOT listed: accepted insertions are already part of the
    body, and listing them again put every inserted figure into the context
    window twice — a "sum the personnel costs" prompt double-counted them.
    """
    import defusedxml.ElementTree as ET
    import zipfile

    try:
        zf = zipfile.ZipFile(docx_path)
    except (zipfile.BadZipFile, FileNotFoundError):
        return ""

    sections: list[str] = []

    with zf:
        names = set(zf.namelist())

        if "word/comments.xml" in names:
            try:
                tree = ET.fromstring(zf.read("word/comments.xml"))
            except ET.ParseError:
                logger.warning(
                    "Could not parse word/comments.xml in %s — comments will "
                    "be missing from the extracted text", docx_path,
                )
                tree = None
            if tree is not None:
                lines = []
                for c in tree.findall(f"{{{_DOCX_W_NS}}}comment"):
                    author = c.attrib.get(f"{{{_DOCX_W_NS}}}author", "Unknown")
                    date = c.attrib.get(f"{{{_DOCX_W_NS}}}date", "")
                    text = _docx_text_of(c)
                    if not text:
                        continue
                    header = f"- **{author}**"
                    if date:
                        header += f" ({date})"
                    lines.append(f"{header}: {text}")
                if lines:
                    sections.append("## Comments\n" + "\n".join(lines))

        if "word/document.xml" in names:
            try:
                doc_tree = ET.fromstring(zf.read("word/document.xml"))
            except ET.ParseError:
                logger.warning(
                    "Could not parse word/document.xml in %s — tracked-change "
                    "deletions will be missing from the extracted text",
                    docx_path,
                )
                doc_tree = None
            if doc_tree is not None:
                changes: list[str] = []
                for el in doc_tree.iter(f"{{{_DOCX_W_NS}}}del"):
                    text = _docx_text_of(el)
                    if not text:
                        continue
                    author = el.attrib.get(f"{{{_DOCX_W_NS}}}author", "Unknown")
                    date = el.attrib.get(f"{{{_DOCX_W_NS}}}date", "")
                    suffix = f" ({date})" if date else ""
                    changes.append(f"- **Deleted** by {author}{suffix}: {text}")
                if changes:
                    sections.append(
                        "## Tracked changes\n"
                        "_The following text was deleted in tracked changes "
                        "and is NOT part of the document body above._\n"
                        + "\n".join(changes)
                    )

    return "\n\n".join(sections)


def remove_images_from_markdown(markdown_text: str) -> str:
    """Remove all image references and their size attributes from markdown text."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", "", markdown_text)
    text = re.sub(r"!\[([^\]]*)\]\[[^\]]*\]", "", text)
    text = re.sub(r'\{[^}]*(?:width|height)\s*=\s*"[^"]*"[^}]*\}', "", text)
    text = re.sub(r'\{[^{}]*="[^"]*"[^{}]*\}', "", text)
    text = re.sub(r"^\s*\[[^\]]+\]:\s*[^\s]+.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n\s*\n\s*\n", "\n\n", text)
    text = re.sub(r"^\s+$", "", text, flags=re.MULTILINE)
    return text.strip()


def _xlsx_sheet_markers(text: str) -> list[dict]:
    """Recover per-sheet char offsets from extract_text_from_xlsx output.

    The xlsx extractor uses unique ``## {sheet_name}`` headers as section
    boundaries. Parsing them back out is cheaper than refactoring the whole
    builder to thread markers through every branch.
    """
    markers: list[dict] = []
    for m in re.finditer(r"(?m)^## (.+?)$", text):
        markers.append({"char_offset": m.start(), "kind": "sheet", "value": m.group(1).strip()})
    return markers


#: Page boundary an OCR service writes into its output: ``<!-- page N -->`` on
#: its own line. Invisible when rendered; parsed here into exact markers.
_OCR_PAGE_MARKER_RE = re.compile(r"^[ \t]*<!--\s*page\s+(\d+)\s*-->[ \t]*(?:\r?\n)*", re.MULTILINE)


def split_ocr_page_markers(text: str) -> tuple[str, list[dict] | None]:
    """Strip ``<!-- page N -->`` boundaries from OCR output.

    Returns the text without them and one exact page marker per page
    (``char_offset`` into the returned text). Markers is ``None`` when the
    service wrote no boundaries, so the caller falls back to interpolation.
    A service that sanitizes its output (the dgx-stack OCR service escapes
    every comment the page itself contains) guarantees these are its own.
    """
    if not text or "<!--" not in text:
        return text, None
    parts: list[str] = []
    markers: list[dict] = []
    pos = 0
    length = 0
    for m in _OCR_PAGE_MARKER_RE.finditer(text):
        chunk = text[pos:m.start()]
        parts.append(chunk)
        length += len(chunk)
        markers.append({"char_offset": length, "kind": "page", "value": int(m.group(1))})
        pos = m.end()
    if not markers:
        return text, None
    parts.append(text[pos:])
    clean = "".join(parts)
    # A blank trailing page puts its marker past the last character; clamp so
    # every marker points into the text like interpolated ones do.
    last = max(0, len(clean) - 1)
    for mk in markers:
        mk["char_offset"] = min(mk["char_offset"], last)
    return clean, markers


def _interpolate_page_markers(text: str, num_pages: int) -> list[dict]:
    """Approximate page boundaries by spreading them evenly across the text.

    Used when we know the page count (from PyMuPDF) but the text body came
    from a service that didn't preserve page structure (the OCR endpoint).
    Treats the text as uniformly dense — a rough heuristic, but good enough
    for "this answer is from somewhere around page 234" citations.

    Markers carry ``"approximate": True`` so consumers can tell an estimated
    boundary from a measured one (``_pymupdf_extract_with_pages`` emits the
    same shape without the flag). Anything that shows a page number to a user
    or a model should hedge accordingly — a confident citation off an
    interpolated offset is a fabricated one. Markers persisted before this
    flag existed have no key, and read as exact.
    """
    if num_pages <= 0 or not text:
        return []
    length = len(text)
    step = max(1, length // num_pages)
    return [
        {
            "char_offset": min(length - 1, i * step),
            "kind": "page",
            "value": i + 1,
            "approximate": True,
        }
        for i in range(num_pages)
    ]


def pdf_page_count(pdf_path: str) -> int:
    """Cheap page-count read via PyMuPDF. Returns 0 if it can't open the file.

    0 means "unknown", not "no pages" — callers that gate on a page count
    (sparse-text detection) must treat it as absent rather than as a real
    measurement, which is why the failure is logged at warning here.
    """
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as doc:
            count: int = doc.page_count
            return count
    except Exception as e:
        logger.warning(
            "Could not read PDF page count for %s (%s) — sparse-text "
            "detection is disabled for this document", pdf_path, e,
        )
        return 0


def pdf_has_ocrable_content(pdf_path: str) -> bool:
    """True if any page could plausibly yield real text via OCR.

    The OCR endpoint is a vision-LLM service; handed a blank page it
    fabricates plausible text rather than returning nothing, and that
    fabrication is long enough to pass the MIN_PDF_TEXT_LENGTH acceptance
    gate. So before OCR runs, prove there is something to read.

    A page counts as having content if it has a text layer or a filled
    form field. Other pages, including scans, are tested for rendered ink,
    since OCR consumes the rendered page: vector/outlined text (fonts
    converted to curves) shows up as dark pixels, while a decorative white
    background rectangle does not. A page that rasterizes to uniform white
    gives OCR nothing but an invitation to hallucinate.

    Fails open (returns True) if the file can't be opened or a page can't
    be rendered, so OCR still gets its chance on odd-but-valid PDFs.
    """
    import pymupdf

    try:
        with pymupdf.open(pdf_path) as doc:
            for page in doc:
                if (page.get_text("text") or "").strip():
                    return True
                if any(
                    (w.field_value or "").strip() for w in page.widgets() or []
                ):
                    return True
                if _rendered_page_has_ink(page, scanned=bool(page.get_image_info())):
                    return True
    except Exception as e:
        logger.warning(
            "Blank-page precheck could not inspect %s (%s) — assuming content",
            pdf_path, e,
        )
        return True
    return False


def _classify_pdf(pdf_path: str) -> PdfClassification | None:
    """Classify with pdf-inspector; None when it can't run. Never raises."""
    try:
        import pdf_inspector
    except ImportError:
        return None

    try:
        return pdf_inspector.classify_pdf(pdf_path)
    except Exception as e:
        logger.warning("pdf-inspector classification failed for %s: %s", pdf_path, e)
        return None


def _ocr_all_pdfs() -> bool:
    """Whether the deployment set ``OCR_ALL_PDFS``: every PDF goes to OCR, with
    no local fallback. An environment setting, read without touching the
    database, so it costs nothing per document."""
    try:
        from app.config import Settings

        # "is True": only a real, parsed setting turns this on — never a
        # mocked or malformed value that merely happens to be truthy.
        return Settings().ocr_all_pdfs is True
    except Exception as e:  # noqa: BLE001 — a settings hiccup keeps the default flow
        logger.warning("Could not read OCR_ALL_PDFS setting: %s", e)
        return False


def _local_markdown_extract_from_pdf(
    pdf_path: str, classification: PdfClassification | None,
) -> tuple[str, list[dict]] | None:
    """Given a PDF's pdf-inspector classification, extract structured
    Markdown locally when it's confidently text-based with no pages flagged
    for OCR — skipping the OCR round-trip entirely.

    Most research-admin PDFs (proposals, budgets, reports) are digitally
    native, not scanned, so this fast path is expected to fire for the
    majority of uploads: sub-5ms classification, no network call, and
    Markdown with real table/heading structure that flat OCR/PyMuPDF text
    doesn't have.

    Returns None — signalling "not a fit for the fast path" — for anything
    scanned, image-based, mixed, low classifier confidence, a failed
    classification (``classification is None``), or any error, so the
    caller falls through to the existing OCR-first flow unchanged. This
    function never raises.
    """
    parsed = _fast_path_parse(pdf_path, classification)
    if parsed is None or classification is None:
        return None
    result, problem = parsed
    if problem:
        logger.info(
            "pdf-inspector fast path declined for %s: page(s) %s need OCR "
            "or came back empty but are not blank",
            pdf_path, [n + 1 for n in problem],
        )
        return None

    joined = _join_pages(_checked_markdown_pages(pdf_path, result, problem))
    if joined is None:
        return None
    text, markers = joined

    logger.info(
        "pdf-inspector fast path: extracted %d chars from %s locally, "
        "skipping OCR (confidence=%.2f, tables_on_pages=%s)",
        len(text), pdf_path, classification.confidence, result.pages_with_tables,
    )
    return text, markers


def _fast_path_parse(pdf_path: str, classification: PdfClassification | None) -> tuple[PagesExtractionResult, list[int]] | None:
    """pdf-inspector's full parse and the 0-indexed pages it did not read.

    None when the document is not a fit for the fast path at all: no
    classification, not confidently text-based, pages flagged by the
    classifier up front, or a parse that failed. Never raises.

    The classification is a lightweight pass; the full parse can still flag
    a page ("text here is unreliable, use OCR") and hands it back with empty
    Markdown. Skipping it dropped the page from the document without a word
    (support ticket: a budget ledger's totals page). So a flagged page, or an
    empty one that is not blank, is a problem page the caller must read some
    other way. ``pages_needing_ocr`` on the parse result is 1-indexed, unlike
    the classifier's.
    """
    if classification is None:
        return None

    try:
        import pdf_inspector
    except ImportError:
        return None

    if (
        classification.pdf_type != "text_based"
        or classification.confidence < _PDF_INSPECTOR_MIN_CONFIDENCE
        or classification.pages_needing_ocr
    ):
        return None

    try:
        result = pdf_inspector.extract_pages_markdown(pdf_path)
    except Exception as e:
        logger.warning("pdf-inspector extraction failed for %s: %s", pdf_path, e)
        return None

    flagged = (
        {n - 1 for n in (getattr(result, "pages_needing_ocr", None) or [])}
        | {p.page for p in result.pages if getattr(p, "needs_ocr", False)}
    )
    empty = {p.page for p in result.pages if not (p.markdown or "").strip()}
    # A blank page is not a problem even when flagged: there is nothing to
    # read, and OCR's vision model invents text for a blank page.
    problem = sorted(
        n for n in flagged | empty if not _pages_are_blank(pdf_path, [n])
    )
    return result, problem


def _pairs_kept(text: str, pairs: list[tuple[str, str]]) -> float:
    """Share of (label, value) pairs whose value follows its label on one
    line of ``text``, Markdown emphasis and table pipes aside."""
    if not pairs:
        return 1.0

    def norm(s: str) -> str:
        return " ".join(re.sub(r"[*_|`]+", " ", s).split()).lower()

    lines = [norm(line) for line in text.splitlines()]
    kept = 0
    for label, value in pairs:
        lab, val = norm(label), norm(value)
        if any(lab in line and val in line[line.find(lab) + len(lab):] for line in lines):
            kept += 1
    return kept / len(pairs)


# A fast-path line that suggests a form's labels and values were parted: a
# label ending in a currency sign or leader dots with no figure after it.
_LABEL_AWAITING_RE = re.compile(r"(?:[$€£]|\.{4,}|…{2,})\s*$")


def _may_be_scattered(markdown: str) -> bool:
    """Whether a fast-path page's Markdown has three or more lines that are
    a label waiting for its figure, or nothing but figures — or a table cell
    holding a whole column of figures ("4 4 4 4 1 1", a quote's quantities).
    Only such a page is checked against its layout: opening a page in
    PyMuPDF can cost a third of a second, and the fast path reads most
    documents in milliseconds."""
    hits = 0
    for line in markdown.splitlines():
        if "|" in line and any(
            len(cell.split()) >= 3 and all(_is_form_value(t) for t in cell.split())
            for cell in line.split("|")
        ):
            return True
        line = re.sub(r"[*_|`#>]+", " ", line).strip()
        if line and (
            _LABEL_AWAITING_RE.search(line)
            or all(_is_form_value(t) or _FORM_CONNECTOR.fullmatch(t) for t in line.split())
        ):
            hits += 1
            if hits >= 3:
                return True
    return False


_LETTER_WORD_RE = re.compile(r"[^\W\d_]{3,}")


def _reads_the_same_words(markdown: str, reading: str) -> bool:
    """Whether PyMuPDF's reading of a page has nine in ten of the distinct
    words pdf-inspector's Markdown has. A font PyMuPDF decodes to glyph IDs —
    a subaward's ")'3&RVW5HLPEXUVHPHQW" for "FDP Cost Reimbursement" — reads
    as gibberish there, and the Markdown must stand. Distinct words, not
    counts: Markdown that prints a block twice, as an NSF notice's personnel
    rows came out once as prose and again as a table, holds more of each
    word than the page does."""
    md = {w.lower() for w in _LETTER_WORD_RE.findall(markdown)}
    rd = {w.lower() for w in _LETTER_WORD_RE.findall(reading)}
    return bool(md) and len(md & rd) >= 0.9 * len(md)


# A Markdown table row, and a field name the way pdf-inspector writes a form's.
_MD_TABLE_ROW_RE = re.compile(r"^\|", re.MULTILINE)
_MD_BOLD_LABEL_RE = re.compile(r"\*\*[^*\n]{1,60}:\*\*")
# Markup around the words of a fast-path page: a link's target, which repeats
# its text, and HTML tags such as <u> (not an address in angle brackets).
_MD_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")
# A page whose Markdown keeps at most _MARKDOWN_MAX_BONDS_KEPT of its layout
# bonds (_layout_bonds), where PyMuPDF's reading keeps at least
# _READING_MIN_BONDS_KEPT, is read by PyMuPDF. With fewer than
# _MIN_LAYOUT_BONDS bonds the share says too little about the page.
_MIN_LAYOUT_BONDS = 15
_MARKDOWN_MAX_BONDS_KEPT = 0.75
_READING_MIN_BONDS_KEPT = 0.95
# Letters and digits a reading may hold between a label and its figure and
# still keep them together: the last line of a wrapped label ("Count").
_PAIR_GAP = 12


def _may_read_across(markdown: str) -> bool:
    """Whether a fast-path page's Markdown looks like a form's: a table, or
    two or more bold "Label:" fields. pdf-inspector reads such a page in
    rows, and where the page stacks its fields in columns instead the rows
    it makes cut across them. Only such a page is checked against its layout
    (see ``_may_be_scattered`` on the cost)."""
    return bool(_MD_TABLE_ROW_RE.search(markdown)) or len(_MD_BOLD_LABEL_RE.findall(markdown)) >= 2


def _letters_and_digits(text: str, *, markdown: bool = False) -> str:
    """``text`` as its NFKC-folded letters and digits alone. Emphasis, table
    pipes, line breaks, a hyphen at a line's end and a superscript footnote
    mark (¹⁰ for 10) differ between Markdown and PyMuPDF's text without the
    reading differing."""
    if markdown:
        text = _HTML_TAG_RE.sub(" ", _MD_LINK_TARGET_RE.sub("]", text))
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


def _layout_bonds(lines: list[dict]) -> list[tuple[str, str, int]]:
    """What a page shows together, as (first, second, gap): two lines the
    content stream writes one after the other, one right under the other in
    one column — a wrapped label, a contact's name over their email — and
    each figure with the label beside it on its row (``_value_links``). A
    reading keeps a bond when the second text follows the first with at
    most ``gap`` letters and digits between. A column of figures is a
    table's, read across its rows, so figures stacked on figures are not
    bonds."""
    bonds: list[tuple[str, str, int]] = []
    for above, below in zip(lines, lines[1:]):
        if _is_form_value(above["text"]) or _is_form_value(below["text"]):
            continue
        h = min(above["h"], below["h"])
        if not above["y1"] - 0.3 * h <= below["y0"] <= above["y1"] + 0.8 * h:
            continue
        if min(above["x1"], below["x1"]) <= max(above["x0"], below["x0"]):
            continue
        bonds.append((above["text"], below["text"], 0))
    bonds.extend(
        (lines[lab]["text"], lines[val]["text"], _PAIR_GAP)
        for lab, val, is_label in _value_links(lines) if is_label
    )
    return bonds


def _bonds_kept(text: str, bonds: list[tuple[str, str, int]], *, markdown: bool = False) -> float | None:
    """Share of ``bonds`` that ``text`` keeps; None for fewer than
    _MIN_LAYOUT_BONDS of them with letters or digits in both texts."""
    flat = _letters_and_digits(text, markdown=markdown)
    counted = kept = 0
    for first, second, gap in bonds:
        a, b = _letters_and_digits(first), _letters_and_digits(second)
        if not a or not b:
            continue
        counted += 1
        at = flat.find(a)
        while at != -1:
            end = at + len(a)
            if flat.find(b, end, end + gap + len(b)) != -1:
                kept += 1
                break
            at = flat.find(a, at + 1)
    if counted < _MIN_LAYOUT_BONDS:
        return None
    return kept / counted


def _fast_path_page_texts(
    pdf_path: str, result: PagesExtractionResult, skip: Collection[int] = (),
) -> dict[int, str]:
    """0-indexed page -> pdf-inspector's Markdown for it, but a form page
    whose Markdown parts what the page shows together is read by PyMuPDF
    instead, when that reading has the Markdown's words:

    - one whose Markdown parts most of its labels from their values while
      the content stream does too (see ``_form_page_reading``) is read in
      visual order: on the BLM Notice of Award the Markdown listed budget
      lines a–n with no figures;
    - one whose Markdown breaks a quarter or more of the bonds its layout
      shows (``_layout_bonds``) while PyMuPDF's reading keeps them is read
      as the stream writes it. On NSF award notices the Markdown printed the
      contact table's phone numbers below it in reverse column order, listed
      every budget label and then every figure, ran three budget lines and
      their figures into one row, and split a collaborative table's names
      from their institutions; the stream wrote each contact, each budget
      line and each table row whole.

    Pages in ``skip`` are left out. Never raises; on any error the Markdown
    stands."""
    texts = {p.page: p.markdown or "" for p in result.pages if p.page not in skip}
    suspects = [
        n for n, markdown in texts.items() if _may_be_scattered(markdown) or _may_read_across(markdown)
    ]
    if not suspects:
        return texts
    try:
        import pymupdf

        with pymupdf.open(pdf_path) as doc:
            for n in suspects:
                markdown, page = texts[n], doc[n]
                lines = _page_lines(page)
                form = _form_page_reading(page, lines)
                if form is not None:
                    if _pairs_kept(markdown, form[1]) >= 0.5:
                        continue
                    reading, how = _pymupdf_page_text(page, lines), "separates labels from values"
                else:
                    bonds = _layout_bonds(lines)
                    share = _bonds_kept(markdown, bonds, markdown=True)
                    if share is None or share > _MARKDOWN_MAX_BONDS_KEPT:
                        continue
                    reading = _pymupdf_page_text(page, lines)
                    if (_bonds_kept(reading, bonds) or 0.0) < _READING_MIN_BONDS_KEPT:
                        continue
                    how = f"keeps {share:.0%} of what its layout shows together"
                if _reads_the_same_words(markdown, reading):
                    logger.info(
                        "Page %d of %s is a form whose Markdown %s; reading it with PyMuPDF",
                        n + 1, pdf_path, how,
                    )
                    texts[n] = reading
    except Exception as e:  # noqa: BLE001 — the fast path's own reading stands
        logger.warning("Could not check %s for scattered form pages: %s", pdf_path, e)
    return texts


def _checked_markdown_pages(
    pdf_path: str, result: PagesExtractionResult, problem: list[int],
) -> dict[int, str]:
    """Recover substantial native text omitted from an otherwise successful local parse.

    A rate agreement returned just the last table row and footer without
    setting needs_ocr. Only check unflagged pages of a confident text-based
    PDF. Flagged pages and forced OCR keep their own recovery paths.
    """
    import pymupdf

    # Form pages whose Markdown parts what the page shows together are
    # already read by PyMuPDF (_fast_path_page_texts).
    pages = {n + 1: t for n, t in _fast_path_page_texts(pdf_path, result, skip=problem).items()}
    try:
        with pymupdf.open(pdf_path) as doc:
            for number, markdown in pages.items():
                if not markdown.strip():
                    continue
                page = doc[number - 1]
                native = page.get_text("text")
                if len(markdown) * 2 >= len(native):
                    continue
                native_words = set(_COVERAGE_WORD_RE.findall(native.lower()))
                matched = native_words.intersection(_COVERAGE_WORD_RE.findall(markdown.lower()))
                # Require overlapping readings and substantial missing vocabulary:
                # whitespace and repeated text alone do not justify a replacement.
                if (
                    len(matched) >= 3
                    and len(native_words - matched) >= _COVERAGE_MIN_WORDS
                    and len(matched) * 2 < len(native_words)
                ):
                    pages[number] = _pymupdf_page_text(page)
    except Exception as exc:
        logger.warning("Could not check local Markdown coverage for %s: %s", pdf_path, exc)
    return pages


def _join_pages(page_texts: dict[int, str]) -> tuple[str, list[dict]] | None:
    """Join 1-indexed page texts in page order, with a marker per page that
    has text. None when the whole is too short to count as a reading."""
    parts: list[str] = []
    markers: list[dict] = []
    cursor = 0
    for number in sorted(page_texts):
        page_text = page_texts[number]
        if not page_text.strip():
            continue
        markers.append({"char_offset": cursor, "kind": "page", "value": number})
        if parts:
            cursor += 1
        parts.append(page_text)
        cursor += len(page_text)
    text = "\n".join(parts)
    if len(text.strip()) < MIN_PDF_TEXT_LENGTH:
        return None
    return text, markers


def _single_page_pdf(pdf_path: str, page_index: int, out_path: str) -> None:
    """Write 0-indexed page ``page_index`` of ``pdf_path`` as its own PDF."""
    import pymupdf

    with pymupdf.open(pdf_path) as src, pymupdf.open() as one:
        one.insert_pdf(src, from_page=page_index, to_page=page_index)
        one.save(out_path)


def _fast_path_with_page_ocr(
    pdf_path: str, classification: PdfClassification | None, report: dict, *,
    local_on_ocr_outage: bool = False,
    on_stage: Callable[[str], None] | None = None,
) -> tuple[str, list[dict]] | None:
    """The fast path's reading, with only the pages it could not read sent
    to OCR.

    Declining the whole fast path over one flagged page sent the entire file
    to OCR and threw away the pages already read — and the OCR service then
    dropped a different page, silently (support ticket: a 3-page budget
    ledger whose 27-row expense page vanished once its totals page was
    fixed). Here the pages read locally stay exactly as read, each problem
    page goes to OCR on its own, and a page OCR returns nothing for falls
    back to its PyMuPDF text layer; a page no reader gets text from is named
    in ``report["unread_pages"]``.

    None — the caller then takes the whole-document OCR path — when the
    document is not a fast-path fit, has no problem pages (the plain fast
    path handles it), has too many to OCR one by one, or has nothing the
    fast path read. An OCR outage propagates for the task's retry unless
    ``local_on_ocr_outage`` says this is the last attempt, in which case the
    problem pages are read locally and named as unread where that fails.
    """
    parsed = _fast_path_parse(pdf_path, classification)
    if parsed is None:
        return None
    result, problem = parsed
    if not problem or len(problem) > _MAX_PAGES_OCR_ONE_BY_ONE:
        return None
    page_texts = _checked_markdown_pages(pdf_path, result, problem)
    if not any(t.strip() for t in page_texts.values()):
        return None

    import tempfile

    import pymupdf

    from app.services import ocr_client

    _report_stage(on_stage, "ocr")
    logger.info(
        "pdf-inspector fast path for %s: keeping %d page(s) read locally, "
        "sending page(s) %s to OCR", pdf_path, len(page_texts),
        [n + 1 for n in problem],
    )

    unread: list[int] = []
    outage = False
    with tempfile.TemporaryDirectory() as tmp, pymupdf.open(pdf_path) as doc:
        for n in problem:
            ocr_text = ""
            if not outage:
                one_page = os.path.join(tmp, f"page-{n + 1}.pdf")
                try:
                    _single_page_pdf(pdf_path, n, one_page)
                    ocr_text, _ = split_ocr_page_markers(
                        ocr_extract_text_from_pdf(one_page, report={})
                    )
                except ocr_client.OcrUnavailableError:
                    if not local_on_ocr_outage:
                        raise
                    outage = True
                except Exception as e:  # noqa: BLE001 — degrade to the text layer
                    logger.warning(
                        "OCR of page %d of %s raised, using its text layer: %s",
                        n + 1, pdf_path, e,
                    )
            if ocr_text.strip():
                page_texts[n + 1] = ocr_text
                continue
            # OCR is down or read nothing: the text layer is the backup, as it
            # is for the whole-document path, and a page it cannot read either
            # is named rather than dropped.
            page = doc[n]
            local = _pymupdf_page_text(page)
            if outage:
                # The fast path flagged this page and OCR never saw it, so its
                # text layer is unvetted: hold it to the quality bar the
                # whole-document outage fallback uses, and name the page either
                # way so the stored warning says OCR still owes it a reading
                # and Retry extraction knows to re-read it.
                from app.config import Settings
                from app.utils.extraction_quality import nonletter_ratio

                if local.strip() and nonletter_ratio(local) <= Settings().extraction_max_nonletter_ratio:
                    page_texts[n + 1] = local
                unread.append(n + 1)
                continue
            if local.strip():
                page_texts[n + 1] = local
            if _page_has_unread_content(page, local):
                unread.append(n + 1)

    joined = _join_pages(page_texts)
    if joined is None:
        return None
    if unread:
        logger.warning(
            "PDF %s: page(s) %s show content no reader could read — they are "
            "missing from the extracted text", pdf_path, unread,
        )
        report["unread_pages"] = unread
    if outage:
        report["ocr_unavailable_local_fallback"] = True
    return joined


def _pages_are_blank(pdf_path: str, pages: list[int]) -> bool:
    """True when every 0-indexed page in ``pages`` holds nothing to read: no
    text layer and nothing drawn. False when unsure — the caller then takes
    the thorough path rather than dropping a page."""
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as doc:
            for n in pages:
                page = doc[n]
                text = _pymupdf_page_text(page)
                if text.strip() or _page_has_unread_content(page, text):
                    return False
    except Exception as e:
        logger.warning("Could not check %s for blank pages: %s", pdf_path, e)
        return False
    return True


def _pages_missing_from_ocr(pdf_path: str, ocr_text: str) -> list[int]:
    """1-indexed pages whose text layer is substantial but barely appears in
    ``ocr_text`` — pages the OCR service left out of its conversion.

    OCR returns one string with no page boundaries, and nothing checked it
    covered every page: a service that skipped a page produced a document
    stored as complete with that page gone (support ticket: 27 expense rows
    missing, chat denying an account the PDF shows). Only pages with a real
    text layer can be checked; a scanned page has nothing to compare against.
    Callers skip this when the classifier distrusts the text layer, since
    glyph-ID mojibake would never match. Never raises.
    """
    ocr_words = set(_COVERAGE_WORD_RE.findall(ocr_text.lower()))
    try:
        import pymupdf

        with pymupdf.open(pdf_path) as doc:
            page_words = [
                set(_COVERAGE_WORD_RE.findall(_pymupdf_page_text(page).lower()))
                for page in doc
            ]
    except Exception as e:  # noqa: BLE001 — a coverage check must never fail a read
        logger.warning("Could not check OCR page coverage for %s: %s", pdf_path, e)
        return []
    # Only words no other page has: ledger pages share their column headers,
    # account labels and even amounts, so a page OCR skipped still "matched" a
    # third of its words through the pages OCR did read.
    counts: dict[str, int] = {}
    for words in page_words:
        for w in words:
            counts[w] = counts.get(w, 0) + 1
    missing: list[int] = []
    for i, words in enumerate(page_words, start=1):
        own = {w for w in words if counts[w] == 1}
        if len(own) < _COVERAGE_MIN_WORDS:
            continue
        if len(own & ocr_words) / len(own) < _COVERAGE_MIN_FRACTION:
            missing.append(i)
    if missing:
        logger.warning(
            "PDF %s: OCR text is missing page(s) %s that the text layer shows",
            pdf_path, missing,
        )
    return missing


def _text_layer_untrustworthy(classification: PdfClassification | None) -> bool:
    """True when pdf-inspector's document-level verdict says the text layer
    may be untrustworthy.

    `image_based` is the verdict a CID-mangled text layer gets (subset
    fonts, no usable ToUnicode CMap: extraction yields glyph IDs, not
    characters), and the text PyMuPDF scrapes off such a file is mojibake.
    The non-letter ratio cannot separate these, because legitimate
    box-drawing, combining marks and similar score just as high.

    The verdict alone is not proof of garbage, though: a slide deck or
    figure-heavy document gets it too. That is why the caller's gate also
    requires that OCR actually ran and could not read the pages — see
    ``_read_pdf_text_and_markers``.

    pdf-inspector emits this verdict at a fixed confidence, so no
    threshold is applied here.
    """
    return (
        classification is not None
        and classification.pdf_type == "image_based"
    )


def _local_reading_for_ocr_outage(
    pdf_path: str, classification: PdfClassification | None, report: dict,
) -> tuple[str, list[dict]] | None:
    """The local reading to store when OCR is down for good, or None to fail.

    Since #946 a PDF with a page no reader got text from (usually a picture
    of a page) skips the fast path for OCR, so an OCR outage failed the
    whole document where it used to be stored with that page missing. On the
    task's last attempt this takes the PyMuPDF reading instead, with the
    ``unread_pages`` it reports — the same warning #946 added — so the user
    gets the document and a visible "page N could not be read" note (#955).

    Only for that case. None — the outage then fails the document as before —
    when the reading is empty (a fully scanned file: nothing to store), when
    it reports no unread pages (OCR was wanted for something else, such as
    pages whose text layer the classifier distrusts), when the classifier
    calls the text layer glyph-ID mojibake, or when the text is low quality
    by the same ratio that refuses a stored reading. Never raises.
    """
    try:
        if _text_layer_untrustworthy(classification):
            logger.warning(
                "OCR outage on final attempt for %s: classifier says image_based, "
                "so the local text layer is not stored — failing", pdf_path,
            )
            return None
        local_report: dict = {}
        text, markers = _pymupdf_extract_with_pages(pdf_path, report=local_report)
        unread = local_report.get("unread_pages") or []
        if not text.strip():
            logger.warning(
                "OCR outage on final attempt for %s: no local text to store — failing",
                pdf_path,
            )
            return None
        if not unread:
            logger.warning(
                "OCR outage on final attempt for %s: OCR was needed for more than "
                "unread pages, so the local reading is not stored — failing",
                pdf_path,
            )
            return None
        from app.config import Settings
        from app.utils.extraction_quality import nonletter_ratio

        ratio = nonletter_ratio(text)
        if ratio > Settings().extraction_max_nonletter_ratio:
            logger.warning(
                "OCR outage on final attempt for %s: local reading is low quality "
                "(non-letter ratio %.2f) — failing rather than storing it",
                pdf_path, ratio,
            )
            return None
    except Exception as e:  # noqa: BLE001 — a fallback must never replace the outage
        logger.warning(
            "OCR outage on final attempt for %s: local reading failed (%s) — failing",
            pdf_path, e,
        )
        return None
    # Anything the failed OCR attempts recorded describes text not being used.
    report.pop("partial", None)
    report.pop("errors", None)
    report["unread_pages"] = unread
    report["ocr_unavailable_local_fallback"] = True
    logger.warning(
        "OCR outage on final attempt for %s: storing the local reading with "
        "page(s) %s marked unread instead of failing the document",
        pdf_path, unread,
    )
    return text, markers


def _report_stage(on_stage: Callable[[str], None] | None, stage: str) -> None:
    """Tell the caller the read has reached ``stage``, and never fail over it.

    A status update is reporting, not extraction: if the caller's callback
    raises — a dropped Mongo connection, a deleted document — the document
    must still be read. Swallowing here keeps that guarantee at the one place
    it is made, rather than asking every future caller to be careful.
    """
    if on_stage is None:
        return
    try:
        on_stage(stage)
    except Exception as e:  # noqa: BLE001 — a status write must never fail a read
        logger.warning("Stage callback for '%s' failed (continuing): %s", stage, e)


def _extract_pdf_text_and_markers(
    file_path: str, report: dict | None = None, *,
    force_ocr: bool = False, ocr_required: bool = False,
    local_on_ocr_outage: bool = False,
    on_stage: Callable[[str], None] | None = None,
) -> tuple[str, list[dict]]:
    """The one PDF path: read the text, then remove what the page hides.

    Every reader below — the local Markdown fast path, the OCR service,
    PyMuPDF — reports a PDF's text layer, and a text layer can carry words
    the page never shows (render mode 3, white on white, sub-point type).
    Those words are how a prompt injection reaches chat, extraction and
    Deep Analysis dressed as the document's own content, so they are cut
    here, at the single point every caller goes through, rather than
    defended against separately in each prompt downstream.
    """
    text, markers = _read_pdf_text_and_markers(
        file_path, report=report, force_ocr=force_ocr,
        ocr_required=ocr_required, local_on_ocr_outage=local_on_ocr_outage,
        on_stage=on_stage,
    )
    return pdf_hidden_text.scrub_pdf(file_path, text, markers, report=report)


def _read_pdf_text_and_markers(
    file_path: str, report: dict | None = None, *,
    force_ocr: bool = False, ocr_required: bool = False,
    local_on_ocr_outage: bool = False,
    on_stage: Callable[[str], None] | None = None,
) -> tuple[str, list[dict]]:
    """Extract a PDF's text and page markers with the best reader available.

    The pdf-inspector classification decides whether PyMuPDF's local text
    layer may be used as a fallback at all: an ``image_based`` verdict means
    that text layer may be glyph-ID mojibake, so when OCR ran and could not
    read the pages this returns empty rather than storing it (#858). When
    OCR was never asked — no endpoint configured on this deployment — the
    verdict alone is not enough to refuse the only text there is, and the
    PyMuPDF fallback stands as before.

    ``force_ocr`` makes OCR run first, skipping the local fast path, so a
    retry re-reads the pages through OCR instead of the (already-rejected)
    local extraction — but when OCR still comes back empty, or is down
    altogether, a confidently text-based PDF falls back to that local fast
    path rather than to flat PyMuPDF text.

    ``ocr_required`` withdraws that fallback, for the one retry that cannot
    use it: the document's stored text was refused as low quality, so the
    local reading of those same pages is the thing being replaced, not a
    second-best answer. An outage then propagates (the task retries it with
    backoff) and a conversion that completed with nothing usable refuses the
    text layer whatever the classifier said. It implies OCR-first, so it is
    meaningful on its own: returning the local reading without asking OCR
    anything is the outcome it exists to forbid. It has no effect where OCR
    was never asked — no endpoint on this deployment — since there is nothing
    there to require.

    ``local_on_ocr_outage`` is the task's last attempt speaking: OCR is still
    down, and no retry follows. Where the only thing OCR was needed for is
    pages the local reading reports as unread, that local reading is stored
    with those pages named rather than the whole document failed — see
    ``_local_reading_for_ocr_outage`` for what it will and won't accept (#955).
    """
    # A local dict when the caller passed none: the partial-conversion signal
    # the OCR client records here decides below whether page markers can be
    # emitted at all, so it is needed even when no caller wants the report.
    if report is None:
        report = {}
    if not pdf_has_ocrable_content(file_path):
        logger.warning(
            "PDF %s rendered blank on every page — skipping OCR so the "
            "vision model can't fabricate text",
            file_path,
        )
        return "", []

    classification = _classify_pdf(file_path)

    # ocr_all_pdfs: every PDF is read by OCR and nothing else. It rides on
    # ocr_required — no fast path, no local reading on an outage, a failure to
    # ask OCR raises for the task's retry — and closes the one hole
    # ocr_required leaves open (OCR never looked at the pages: unconfigured
    # endpoint, a permanent 4xx), which below fails the document loudly
    # instead of storing PyMuPDF text.
    strict_ocr = _ocr_all_pdfs()
    if strict_ocr:
        ocr_required = True

    fast_path = None
    if not (force_ocr or ocr_required):
        fast_path = _local_markdown_extract_from_pdf(file_path, classification)
        if fast_path is None:
            fast_path = _fast_path_with_page_ocr(
                file_path, classification, report,
                local_on_ocr_outage=local_on_ocr_outage, on_stage=on_stage,
            )
    if fast_path is not None:
        return fast_path

    # Prefer OCR text for accuracy. When OCR is used we lose true page
    # boundaries, so fall back to interpolating against PyMuPDF's page
    # count — approximate, but enough for "around page N" citations.
    from app.services import ocr_client

    # Announced only here, where the fast path has already declined and the
    # round-trip is genuinely about to happen. OCR is where a slow ingestion
    # spends its minutes, and a document that sat on "Extracting text from
    # each page" for the whole of a 25-minute OCR retry envelope told nobody
    # — not the user, not support — which stage was actually stuck.
    _report_stage(on_stage, "ocr")

    try:
        ocr_text = ocr_extract_text_from_pdf(file_path, report=report)
    except ocr_client.OcrUnavailableError:
        # A forced re-read asked for OCR first, not OCR only: when the service
        # is down and the file is confidently text-based, its local Markdown is
        # the right answer, and the caller has already cleared the document's
        # stored text. Every verdict where the fast path declines still raises,
        # so the task retries once OCR is back (#633). A retry forced because
        # the stored text was refused is the exception: that local Markdown is
        # the reading being replaced, so swallowing here would store it again
        # and mark the document complete, and no deferred retry would happen.
        if force_ocr and not ocr_required:
            fast_path = _local_markdown_extract_from_pdf(file_path, classification)
            if fast_path is not None:
                logger.warning(
                    "OCR unavailable during a forced re-read of %s — using the "
                    "local Markdown fast path instead of failing the task",
                    file_path,
                )
                return fast_path
        if local_on_ocr_outage and not ocr_required:
            local = _local_reading_for_ocr_outage(file_path, classification, report)
            if local is not None:
                return local
        # Otherwise deliberately not swallowed: a transient outage must reach
        # the task layer so the whole extraction is retried later, rather than
        # being degraded to whatever PyMuPDF can scrape off a scanned page now.
        raise
    except Exception as e:
        # ocr_extract_text_from_pdf catches everything inside its own retry
        # loop, so what raises out of it is a failure to ask at all — an
        # unreadable system config, a pymongo blip, a key that won't decrypt
        # into a usable value. Under ocr_required the caller has already said
        # a non-OCR reading of these pages is unacceptable, so a failure to
        # reach OCR is the task's failure to retry, not a licence to store
        # the text layer being replaced. Re-raised as OcrUnavailableError
        # rather than bare: the task's catch-all records any other exception
        # as "Text extraction failed" and returns before autoretry_for can
        # see it, so only this type reaches the backoff (#633).
        if ocr_required:
            raise ocr_client.OcrUnavailableError(
                f"could not ask OCR to read {file_path}: {e}"
            ) from e
        logger.warning("OCR raised, falling back to PyMuPDF: %s", e)
        ocr_text = ""
    # An OCR service that writes page boundaries gives exact page markers;
    # otherwise they are interpolated below.
    ocr_text, exact_markers = split_ocr_page_markers(ocr_text or "")
    if strict_ocr and not report.get("ocr_completed"):
        # OCR never read the pages — unconfigured, a key that won't decrypt, or
        # a permanent rejection (400/413/415/422, an HTML error page). Under
        # ocr_all_pdfs there is no lesser reading to fall back to: fail with
        # the reason so an admin sees it, rather than storing text-layer text.
        reason = report.get("ocr_skipped") or "the OCR service rejected the request"
        raise DocumentReadError(
            "OCR is required for every PDF on this deployment, but the OCR "
            f"service did not read this document ({reason}). Check the OCR "
            "endpoint in Admin -> System Config, then retry extraction."
        )
    # A short page is still a real reading when OCR produced it: under
    # ocr_all_pdfs there is no better reader to defer to, so only an empty
    # result counts as "nothing usable".
    min_len = 1 if strict_ocr else MIN_PDF_TEXT_LENGTH
    if ocr_text and len(ocr_text.strip()) >= min_len:
        # Interpolation spreads the *source PDF's* page count uniformly over
        # whatever text OCR returned. When the conversion was partial, the
        # text covers some unknown fraction of those pages, so every marker —
        # hedged or not — is systematically wrong (400 page numbers spread
        # over text from 30 pages). No page beats a wrong page: citations
        # fall back to the document title.
        if report.get("partial"):
            logger.warning(
                "OCR conversion of %s was partial — suppressing page markers, "
                "citations will carry no page numbers",
                file_path,
            )
            return ocr_text, []
        if not _text_layer_untrustworthy(classification):
            missing = _pages_missing_from_ocr(file_path, ocr_text)
            if missing:
                report["unread_pages"] = missing
        if exact_markers:
            return ocr_text, exact_markers
        num_pages = pdf_page_count(file_path)
        return ocr_text, _interpolate_page_markers(ocr_text, num_pages)
    untrustworthy = _text_layer_untrustworthy(classification)
    if (untrustworthy or ocr_required) and report.get("ocr_completed"):
        # OCR ran and could not read the pages, and either the classifier says
        # the local text layer is glyph-ID mojibake or this retry was forced
        # because that layer was already refused as low quality — so there is
        # nothing worth storing. When OCR never looked at the pages — no
        # endpoint on this deployment, a key the worker can't decrypt, a wrong
        # key or an oversized file the service rejected outright, or a request
        # that raised — neither the verdict nor the retry's reason is enough
        # to refuse the only text there is: those cases keep the PyMuPDF
        # fallback below and the existing low-quality notice, exactly as
        # before the gate existed.
        if untrustworthy and classification is not None:
            reason = (
                "classifier says image_based "
                f"({len(classification.pages_needing_ocr or [])} page(s) need OCR)"
            )
        else:
            reason = "this re-read was forced because the stored text was low quality"
        logger.warning(
            "PDF %s: %s and OCR returned %d chars — refusing the local text "
            "layer rather than storing it",
            file_path, reason, len(ocr_text or ""),
        )
        # Every other early return here pops these first: a surviving
        # ``partial`` logs "ingested with warnings" for a document that
        # ingested nothing at all.
        report.pop("partial", None)
        report.pop("errors", None)
        report["text_layer_rejected"] = True
        # Which half of the gate fired. The task's message may only claim the
        # fonts don't map to characters when the classifier is what refused
        # the layer; under ocr_required nothing established that.
        report["text_layer_rejected_reason"] = (
            "classifier" if untrustworthy
            else "ocr_all_pdfs" if strict_ocr
            else "ocr_required"
        )
        return "", []
    # Falling back means the partial OCR text is not what we return, so the
    # partial-conversion warning must not survive onto the PyMuPDF result.
    ocr_report_partial = bool(report.get("partial"))
    ocr_report_errors = list(report.get("errors") or [])
    report.pop("partial", None)
    report.pop("errors", None)
    if force_ocr:
        # A forced re-read asked for OCR first, not OCR only: when the
        # service produced nothing usable, a confidently text-based PDF is
        # still better served by its structured local Markdown than by the
        # flat PyMuPDF text below. The partial-conversion signal above was
        # already popped off ``report`` for the OCR text this fast path is
        # about to discard, so it can't survive onto Markdown that isn't
        # partial at all.
        fast_path = _local_markdown_extract_from_pdf(file_path, classification)
        if fast_path is not None:
            return fast_path
    # OCR unavailable / too little text — PyMuPDF gives us exact boundaries.
    # The PyMuPDF pass is a page-boundary refinement over the OCR text, not a
    # hard requirement. If it fails (corrupt PDF, or the source file was
    # removed between the OCR read and here — a document deleted mid-
    # processing), a short-but-valid OCR result still beats losing the
    # extraction and crashing the task.
    try:
        return _pymupdf_extract_with_pages(file_path, report=report)
    except Exception as e:
        if ocr_text and ocr_text.strip():
            logger.warning(
                "PyMuPDF page extraction failed for %s (%s); using OCR text",
                file_path, e,
            )
            if ocr_report_partial:
                # We are shipping the partial OCR text after all — and, as
                # above, page markers interpolated against the full PDF's
                # page count over partial text would all be wrong.
                report["partial"] = True
                report["errors"] = ocr_report_errors
                return ocr_text, []
            return ocr_text, exact_markers or _interpolate_page_markers(
                ocr_text, pdf_page_count(file_path)
            )
        raise


def extract_text_with_markers(
    file_path: str, file_extension: str, report: dict | None = None,
    *, force_ocr: bool = False, ocr_required: bool = False,
    local_on_ocr_outage: bool = False,
    on_stage: Callable[[str], None] | None = None,
) -> tuple[str, list[dict]]:
    """Like extract_text_from_file, but also returns per-location char offsets.

    Markers are a list of ``{"char_offset": int, "kind": "page"|"sheet",
    "value": int|str}`` entries. Used by the chunker to attach page / sheet
    metadata to ChromaDB chunks so retrieval results can cite their source.

    Locations that can't preserve structure (DOCX text, plaintext, code
    files) return an empty marker list — chunks from those documents simply
    omit page metadata in citations. ``force_ocr`` (PDF only) makes OCR run
    first, skipping the local fast path, so a retry re-reads the pages
    through OCR; ``ocr_required`` (PDF only) additionally refuses any
    non-OCR reading of those pages, for a retry forced because the stored
    text was low quality. ``local_on_ocr_outage`` (PDF only) lets the task's
    final attempt store a good local reading with its unread pages named
    when OCR is down, instead of failing the document.

    ``on_stage`` (PDF only) is called with a pipeline stage name when the read
    reaches one worth reporting — currently ``"ocr"``, just before the OCR
    round-trip. It lets the caller move a document's visible status without
    this module knowing anything about documents or the database.
    """
    ext = file_extension.lower().lstrip(".")

    if ext == "pdf":
        return _extract_pdf_text_and_markers(
            file_path, report=report, force_ocr=force_ocr,
            ocr_required=ocr_required, local_on_ocr_outage=local_on_ocr_outage,
            on_stage=on_stage,
        )

    if ext == "xlsx":
        text = extract_text_from_xlsx(file_path)
        return text, _xlsx_sheet_markers(text)

    # Other formats (docx, txt, html, code) — extract as text, no markers.
    return extract_text_from_file(file_path, ext), []


# Sample sizes for the binary sniff below. The head and tail are checked so a
# binary with a clean text preamble (self-extracting archive, tar whose first
# member is text) can't sneak its tail through, and the byte-level sniff runs
# BEFORE the file is fully read so a 500 MB binary is refused without ever
# materializing it as a Python str in the worker.
_BINARY_SNIFF_BYTES = 1_000_000
# Below this, one stray control byte dominates the ratio (a 19-byte DOS text
# file with its historical \x1a EOF marker is 5.3% "junk"); the density test
# is only meaningful over a real sample. NUL/decode checks still apply.
_BINARY_SNIFF_MIN_LENGTH = 256

# Fraction of never-printable characters above which content is judged to be
# a binary, not text. Uniformly distributed bytes (compressed or encrypted
# data) land around 13%; structured binaries higher. Legacy text is at or
# near zero — the sets below deliberately exclude the C1 range cp1252 uses
# for curly quotes, dashes and €, and ESC, so quote-heavy prose and
# ANSI-colored logs/terminal captures can't trip it.
_BINARY_JUNK_THRESHOLD = 0.05

# Code points no text encoding prints: C0 controls minus real whitespace and
# ESC (see above), DEL, and the five code points cp1252 leaves undefined.
_JUNK_ORDINALS = (
    (set(range(32)) - {ord(c) for c in "\t\n\r\f\x0b"} - {0x1B})
    | {0x7F, 0x81, 0x8D, 0x8F, 0x90, 0x9D}
)
# For bytes.translate / str.translate — deleting junk and measuring the
# shrinkage counts occurrences in C instead of a per-character Python loop.
_JUNK_BYTES = bytes(sorted(_JUNK_ORDINALS - {0}))  # NUL handled separately
_JUNK_STR_TABLE = dict.fromkeys(_JUNK_ORDINALS, None)


def _byte_junk_fraction(sample: bytes) -> float:
    """Never-printable density of a byte sample, NUL excluded.

    NUL is excluded *here* because UTF-16 text is half NULs at the byte
    level; the per-decode check below rejects NULs that survive decoding.
    """
    if len(sample) < _BINARY_SNIFF_MIN_LENGTH:
        return 0.0
    kept = sample.translate(None, _JUNK_BYTES)
    return (len(sample) - len(kept)) / len(sample)


def _looks_like_binary(text: str) -> bool:
    """Whether a decoded string is a binary file wearing a text coat.

    A permissive codec's decode "succeeding" proves nothing (latin-1 maps
    every byte to a character). Two signals separate binaries from text: NUL
    characters (no text encoding decodes to them — a NUL-interleaved result
    means the wrong codec was used), and the density of characters no text
    encoding uses for content.

    Three "is this text?" definitions coexist, each for a different moment:

    * ``app.utils.file_validation.is_valid_file_content`` — the intake
      allow-list. Runs on the upload/attachment bytes before anything is
      stored: magic bytes for the binary formats, and for text extensions
      ``decode_text_bytes`` below on the first 8 MB, so intake and the
      reader apply one rule (it used to be strict UTF-8 on the first 8 KB,
      which refused UTF-16 and cp1252 files; #1288).
    * ``_looks_like_binary`` (this function) — the post-decode gate. Runs on
      the *decoded* string after a codec has accepted the bytes and decides
      whether the result is document text or a binary in a text coat.
    * ``app.utils.extraction_quality.nonletter_ratio`` — a stored quality
      signal on text that *was* accepted (a garbled PDF text layer), shown as
      a warning rather than used to refuse.

    Rule: new code gates on ``_looks_like_binary`` after decode (through
    ``decode_text_bytes`` when it starts from bytes).
    """
    sample = text[:_BINARY_SNIFF_BYTES]
    if not sample:
        return False
    if "\x00" in sample:
        return True
    if len(sample) < _BINARY_SNIFF_MIN_LENGTH:
        return False
    junk = len(sample) - len(sample.translate(_JUNK_STR_TABLE))
    return junk / len(sample) > _BINARY_JUNK_THRESHOLD


def _refuse_binary(file_path: str, file_extension: str) -> "NoReturn":
    desc = f".{file_extension} file" if file_extension else "file"
    # The refusal is deliberate and user-actionable — log it here (the
    # DocumentReadError passthrough below skips the generic handler's log),
    # at warning rather than error so ordinary binary uploads don't page.
    logger.warning("Refusing to ingest %s as text — content looks binary", file_path)
    raise UnreadableFileError(
        f"This {desc} does not appear to contain readable text — it may be "
        "a binary format this system cannot read. If it is a document, "
        "re-save it as PDF, DOCX, or plain text (UTF-8) and upload that."
    ) from None


def read_text_file(file_path: str, file_extension: str) -> str:
    """Read a plain-text file, refusing content that is not actually text.

    The one text reader for both the known-text extensions (txt/csv/code…)
    and the unknown-extension fallback, so a binary gets the same actionable
    refusal whatever it is named, instead of a raw codec error on one path
    and a latin-1 mojibake ingest on the other.

    The decode ladder and its rules are in ``decode_text_bytes``, and the
    whole file is what it judges: the result is exactly
    ``decode_text_bytes(<the file's bytes>)``, which is also what upload
    intake asks, so a file intake accepted is a file this reads.
    """
    with open(file_path, "rb") as f:
        head = f.read(_BINARY_SNIFF_BYTES)
        # Refused on the first sample, before the rest is read, so a huge
        # binary never becomes a Python str in the worker. Only when the
        # sample alone settles it: the UTF-16 signature and the character
        # density are properties of the whole file, and judging them on the
        # head refused files that decode_text_bytes reads.
        if len(head) == _BINARY_SNIFF_BYTES and _head_rules_out_text(head):
            _refuse_binary(file_path, file_extension)
        raw = head + f.read()

    text = decode_text_bytes(raw)
    if text is None:
        _refuse_binary(file_path, file_extension)
    return text


_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
# How much of a UTF-16 decode the plausibility test reads, and the share of
# characters no writing uses above which it is not believed to be UTF-16.
_UTF16_PLAUSIBILITY_CHARS = 65_536
_UTF16_IMPLAUSIBLE_SHARE = 0.02


def _bytes_look_binary(raw: bytes) -> bool:
    """Byte-level density test on the head and, for a large file, the tail.

    Only meaningful for one-byte-per-character encodings: the "never printed"
    byte values are ordinary continuation bytes in UTF-8 (every hiragana
    character is ``E3 81 xx``) and ordinary halves of UTF-16 code units.
    """
    if _byte_junk_fraction(raw[:_BINARY_SNIFF_BYTES]) > _BINARY_JUNK_THRESHOLD:
        return True
    return len(raw) > 2 * _BINARY_SNIFF_BYTES and (
        _byte_junk_fraction(raw[-_BINARY_SNIFF_BYTES:]) > _BINARY_JUNK_THRESHOLD
    )


def _decoded_looks_binary(text: str, *, bytes_vouch_for_tail: bool) -> bool:
    """``_looks_like_binary`` on the head and, for a large text, the tail.

    ``bytes_vouch_for_tail`` says the byte-level test already passed the
    file's tail and is meaningful for this decode. The reader has always read
    such a file on its decoded head alone, so the tail's characters must not
    start refusing it or send it down to cp1252. They are judged where the
    byte-level test says nothing (UTF-8 in a non-Latin script, UTF-16 known
    only by its byte-order mark).
    """
    if _looks_like_binary(text):
        return True
    return (
        not bytes_vouch_for_tail
        and len(text) > 2 * _BINARY_SNIFF_BYTES
        and _looks_like_binary(text[-_BINARY_SNIFF_BYTES:])
    )


def _prefix_rules_out_text(prefix: str) -> bool:
    """Whether every text that starts with ``prefix`` fails ``_looks_like_binary``.

    ``prefix`` is at most the sniff sample. A NUL in it is a NUL in the
    sample; and junk characters that already exceed the threshold share of a
    full-size sample exceed it for any sample that contains them.
    """
    sample = prefix[:_BINARY_SNIFF_BYTES]
    if "\x00" in sample:
        return True
    junk = len(sample) - len(sample.translate(_JUNK_STR_TABLE))
    return junk > _BINARY_JUNK_THRESHOLD * _BINARY_SNIFF_BYTES and junk >= _BINARY_SNIFF_MIN_LENGTH


def _head_rules_out_text(head: bytes) -> bool:
    """Whether no file that starts with ``head`` can pass ``decode_text_bytes``.

    ``head`` is the first ``_BINARY_SNIFF_BYTES`` of a file. This must never
    say yes for a file the full decode would accept, so each rung of the
    ladder has to be dead on these bytes alone:

    * cp1252, latin-1 and BOM-less UTF-16 all require the byte-level test,
      which reads these same bytes first;
    * UTF-8 needs them to be a valid UTF-8 prefix whose characters can still
      pass ``_looks_like_binary``;
    * UTF-16 behind a byte-order mark needs the same of its code units.
    """
    if _byte_junk_fraction(head) <= _BINARY_JUNK_THRESHOLD:
        return False
    text = _try_decode(head, "utf-8-sig", complete=False)
    if text is not None and not _prefix_rules_out_text(text):
        return False
    if head.startswith(_UTF16_BOMS):
        text = _try_decode(head, "utf-16", complete=False)
        if text is not None and not _prefix_rules_out_text(text):
            return False
    return True


def _try_decode(raw: bytes, encoding: str, complete: bool) -> str | None:
    try:
        if complete:
            return raw.decode(encoding)
        # A sample cut from a longer file may end inside a character.
        if encoding.startswith("utf-16"):
            # The incremental utf-16 decoder insists on a byte-order mark, so
            # trim by hand: to a whole code unit, then past a split pair.
            even = raw[: len(raw) - len(raw) % 2]
            try:
                return even.decode(encoding)
            except UnicodeDecodeError:
                return even[:-2].decode(encoding)
        return codecs.getincrementaldecoder(encoding)().decode(raw, final=False)
    except (UnicodeDecodeError, UnicodeError):
        return None


def _utf16_reading_is_implausible(text: str) -> bool:
    """Whether a UTF-16 decode holds too many characters that text doesn't.

    One-byte text decoded two bytes at a time lands on code points that
    writing does not use: unassigned and private-use ones, control characters,
    the invisible bidi and math format characters at U+202A-202E and
    U+2060-206F (a letter next to a space, ",", "." or "-"), and CJK
    Extension A with the hexagrams at U+3400-4DFF (anything next to a capital
    A-M, a digit 4-9 or ":;<=>?@"). Text in any script, emoji, mathematics and
    box drawing included, has next to none of them; the allowance is for a
    rare ideograph or a private-use bullet.

    Measured on English, French, German and Spanish prose, CSV, TSV, JSON,
    Markdown, code, addresses and dates behind "ÿþ" / "þÿ", in both byte
    orders and alignments, 4 to 184,000 bytes: every sample with a space,
    capital, digit or line break in it is implausible by this test except a
    few under 100 bytes. Lower-case letters with nothing between them are
    not: every pair of them is a common ideograph.
    """
    import unicodedata

    sample = text[:_UTF16_PLAUSIBILITY_CHARS]
    odd = 0
    for ch in set(sample):
        category = unicodedata.category(ch)
        if category in ("Cn", "Co", "Cs"):
            pass
        elif category == "Cc":
            if ch in "\t\n\r":
                continue
        elif category == "Cf":
            if not ("\u202a" <= ch <= "\u202e" or "\u2060" <= ch <= "\u206f"):
                continue
        elif not "\u3400" <= ch <= "\u4dff":
            continue
        odd += sample.count(ch)
    return odd > _UTF16_IMPLAUSIBLE_SHARE * len(sample)


def _utf16_bom_is_borne_out(raw: bytes, text: str) -> bool:
    """Whether bytes that start with ``FF FE`` / ``FE FF`` are UTF-16.

    ``text`` is their UTF-16 decode. The two bytes alone prove nothing: they
    are "ÿþ" / "þÿ" in cp1252, and one-byte text behind them decodes
    "successfully", mostly as CJK characters. Two things bear the mark out:

    * a code unit below U+0100 (a line break, separator, digit or Latin
      letter): its high byte is zero, and one-byte text contains no NULs;
    * failing that (a line of Cyrillic, Devanagari or ideographs with no
      ASCII in it), a decode that reads as text. A file saved as "Unicode" is
      far likelier than cp1252 that begins with "ÿþ", so the mark wins unless
      the decode is implausible (``_utf16_reading_is_implausible``).
    """
    body = raw[2:]
    high_bytes = body[1::2] if raw.startswith(b"\xff\xfe") else body[0::2]
    if 0 in high_bytes:
        return True
    return not _utf16_reading_is_implausible(text)


# 0/1 maps for counting ASCII-range UTF-16 code units: a NUL, and its partner
# byte, which is printable or whitespace.
_IS_NUL_TABLE = bytes([1]) + bytes(255)
_IS_ASCII_TEXT_TABLE = bytes(
    1 if 0x20 <= b <= 0x7E or b in b"\t\n\r" else 0 for b in range(256)
)


def _bomless_utf16_encodings(raw: bytes) -> tuple[str, ...]:
    """Byte orders to try for UTF-16 without a byte-order mark.

    Python's ``utf-16`` codec assumes the machine's order when there is no
    mark, which read big-endian text as mojibake. The ASCII-range characters
    say which it is: each is a printable byte and a NUL, the NUL second in a
    little-endian code unit and first in a big-endian one. Other NULs say
    nothing about the order (U+0100 and the low half of an emoji's surrogate
    pair end in one), so they are not counted. Without a majority for
    big-endian it is little-endian, which is what was always tried, and
    little-endian stays the fallback for big-endian-looking bytes; the
    reverse fallback would only add mojibake.
    """
    first, second = raw[0::2], raw[1::2]
    first = first[: len(second)]

    def ascii_units(nuls: bytes, partners: bytes) -> int:
        # Positions where ``nuls`` is 0 and ``partners`` is ASCII text: map
        # each byte to 0/1 and AND the two columns as one big integer.
        is_nul = nuls.translate(_IS_NUL_TABLE)
        is_text = partners.translate(_IS_ASCII_TEXT_TABLE)
        return (int.from_bytes(is_nul, "big") & int.from_bytes(is_text, "big")).bit_count()

    if ascii_units(first, second) > ascii_units(second, first):
        return ("utf-16-be", "utf-16-le")
    return ("utf-16-le",)


def decode_text_bytes(raw: bytes, *, complete: bool = True) -> str | None:
    """Decode the bytes of a plain-text file, or ``None`` when they aren't text.

    The one definition of "this is a text file we can read", shared by the
    reader (``read_text_file``) and the upload/attachment intake check
    (``app.utils.file_validation``). They used to differ: intake accepted only
    strict UTF-8, so a UTF-16 export (Tableau) or a cp1252 CSV (Excel on
    Windows) that this reader handles was refused at upload (#1288).

    ``complete=False`` says ``raw`` is the start of a longer file, so an
    unfinished character at its end is not an error.

    Encodings are tried best-first, and a decode only counts when the result
    looks like text:

    * UTF-8 is judged on its decoded characters. The byte-level density test
      does not apply to it (see ``_bytes_look_binary``); applying it first
      used to refuse valid UTF-8 Japanese text outright.
    * BOM-less UTF-16 ASCII is *valid UTF-8* (as NUL-interleaved junk), so
      "utf-8 decoded it" alone proves nothing: the NUL check sends it on to
      utf-16. Without a byte-order mark utf-16 is only attempted when the NUL
      fraction of the whole input carries the interleaved-ASCII signature,
      because the codec happily "decodes" arbitrary even-length binaries into
      CJK soup; which bytes hold the NULs gives the byte order. With a
      byte-order mark that signature is not required, which is what lets
      UTF-16 text that is mostly non-Latin (few NULs) through, but the mark
      has to be borne out (``_utf16_bom_is_borne_out``): cp1252 text can
      begin with "ÿþ". Known limits: a binary that begins with a UTF-16 BOM,
      has a code unit below U+0100 (or decodes to plausible characters) and
      contains no NUL code unit and no unpaired surrogate decodes as CJK
      characters and is accepted; so does one-byte text behind "ÿþ" that is
      lower-case letters with nothing between them, or contains a NUL.
    * cp1252 and latin-1 are one byte per character, so the byte-level test
      gates them. cp1252 goes first so legacy memos keep their curly quotes
      and €. latin-1 cannot fail, which also means text in another legacy
      encoding (cp1251, GBK…) is read as mojibake rather than refused.
    """
    bytes_look_binary = _bytes_look_binary(raw)

    for encoding in ("utf-8-sig", "utf-8"):
        text = _try_decode(raw, encoding, complete)
        if text is None:
            break  # not UTF-8 under either name
        if not _decoded_looks_binary(text, bytes_vouch_for_tail=not bytes_look_binary):
            return text

    nul_fraction = (raw.count(0) / len(raw)) if raw else 0.0
    # The signature the reader has always required before trying utf-16.
    interleaved_ascii = 0.25 <= nul_fraction <= 0.60 and not bytes_look_binary
    utf16_encodings: tuple[str, ...] = ()
    if raw.startswith(_UTF16_BOMS):
        utf16_encodings = ("utf-16",)
    elif interleaved_ascii:
        utf16_encodings = _bomless_utf16_encodings(raw)
    for encoding in utf16_encodings:
        text = _try_decode(raw, encoding, complete)
        if text is None or _decoded_looks_binary(text, bytes_vouch_for_tail=interleaved_ascii):
            continue
        if encoding == "utf-16" and not (interleaved_ascii or _utf16_bom_is_borne_out(raw, text)):
            continue
        return text

    if bytes_look_binary:
        return None
    for encoding in ("cp1252", "latin-1"):
        text = _try_decode(raw, encoding, complete)
        if text is not None and not _looks_like_binary(text):
            return text
    return None


# An image goes to OCR as a one-page PDF, the only thing the OCR services are
# asked to read. The page is sized so that a service rasterizing it at about
# this density gets the image's own pixels back: at the 72 or 96 per inch an
# image file usually declares, a 4000-pixel photo becomes a 55-inch page, and
# a service that renders pages at a fixed density is handed several times the
# pixels the image has.
_IMAGE_PDF_PIXELS_PER_INCH = 150
# A page shorter than this on its long side is one some PDF readers refuse.
_IMAGE_PDF_MIN_LONG_SIDE_POINTS = 144.0

IMAGE_NO_TEXT_MESSAGE = (
    "No readable text was found in this image. Text in a picture is read by "
    "text recognition (OCR), which returned nothing for it. If the image does "
    "show text, retry, or upload a sharper or larger copy."
)
IMAGE_BLANK_MESSAGE = (
    "This image has no readable text: it looks blank."
)
IMAGE_OCR_NOT_CONFIGURED_MESSAGE = (
    "This image has no readable text yet. Text in a picture is read by text "
    "recognition (OCR), which is not set up on this site. Ask an administrator "
    "to configure OCR in Admin -> System Config, then retry."
)
IMAGE_OCR_REFUSED_MESSAGE = (
    "This image has no readable text yet: the text-recognition (OCR) service "
    "would not read it. Retry, and if it keeps happening ask an administrator "
    "to check the OCR settings in Admin -> System Config."
)


# Long side, in pixels, of the reduced copy an image is first decoded to.
_IMAGE_PREVIEW_LONG_SIDE = 1000
# A picture whose every colour channel varies by no more than this (of 255) is
# one flat colour: there is nothing on it to read.
_IMAGE_UNIFORM_TOLERANCE = 2
# MuPDF reports a damaged image it managed to draw something for as a warning,
# not an error. These are the words those warnings use.
_IMAGE_DAMAGE_WARNING_WORDS = ("premature", "truncated", "zlib error", "ignoring error")


def _decoder_image_size(page: Page) -> tuple[int, int]:
    """Pixel width and height of an image page, as MuPDF's decoder reads them.

    Taken from the decoder's own reading of the header, before any pixel is
    decoded (measured: no memory growth for a 144-megapixel file). Pixels, not
    the page rectangle: that is in points and shrinks with the density the
    file declares.
    """
    images = page.get_image_info()
    if len(images) != 1:
        raise ValueError(f"expected one image, the decoder found {len(images)}")
    return int(images[0]["width"]), int(images[0]["height"])


def _pixmap_is_uniform(pixmap: Any) -> bool:
    """True when an RGB pixmap is one flat colour, give or take compression noise.

    Per channel, so pale text counts as content: yellow on white differs only
    in blue, and a grey-level test at a "nearly white" threshold calls that a
    blank page.
    """
    samples = pixmap.samples
    for channel in range(pixmap.n):
        values = samples[channel::pixmap.n]
        if values and max(values) - min(values) > _IMAGE_UNIFORM_TOLERANCE:
            return False
    return True


def _image_as_single_page_pdf(
    image_path: str, ext: str, header: ImageHeader | None, pdf_path: str,
) -> bool:
    """Decode an image and write it as a one-page PDF at ``pdf_path``.

    ``header`` is what this module's parser read from the file.

    Returns False, writing nothing, when the picture is one flat colour.
    Raises ``UnreadableFileError`` when the image is larger than the bound or
    does not decode as the image it claims to be.

    The size is checked twice before a pixel is decoded: as this module's
    parser reads the header, and as the decoder does. They must agree. The
    bound is enforced here and not only at upload because files reach this
    reader by routes with no upload check (the external automation and
    workflow APIs, chat's direct attachment endpoint).
    """
    import pymupdf

    from app.utils.file_validation import (
        DAMAGED_IMAGE_MESSAGE,
        describe_image_size_problem,
    )

    if header is None or header.width <= 0 or header.height <= 0:
        raise UnreadableFileError(DAMAGED_IMAGE_MESSAGE)
    too_large = describe_image_size_problem(header)
    if too_large:
        raise UnreadableFileError(too_large)

    try:
        pymupdf.TOOLS.reset_mupdf_warnings()
        # Opened as a document rather than inserted as a picture: this is the
        # route that turns a phone photo the way its EXIF orientation says and
        # keeps a PNG's transparency (drawn over the white page). Opening
        # reads the header only. From the path, so that the file's bytes are
        # held once (by MuPDF) and not a second time by Python.
        with pymupdf.open(image_path, filetype=ext) as image_doc:
            if image_doc.is_pdf or image_doc.page_count != 1:
                raise ValueError("not a single image")
            image_page = image_doc[0]
            if _decoder_image_size(image_page) != (header.width, header.height):
                raise ValueError("the decoder reads a different size from the header")
            # The first decode, and only now. A reduced copy is enough to
            # prove the bytes decode and to see whether anything is drawn.
            page_long_side = max(image_page.rect.width, image_page.rect.height)
            preview_long_side = min(max(header.width, header.height), _IMAGE_PREVIEW_LONG_SIDE)
            zoom = preview_long_side / page_long_side
            preview = image_page.get_pixmap(
                matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False,
            )
            uniform = _pixmap_is_uniform(preview)
            del preview
            # Drop the decoded copy MuPDF cached for the preview before the
            # image is decoded again to be embedded.
            pymupdf.TOOLS.store_shrink(100)
            embedded = b"" if uniform else image_doc.convert_to_pdf()
        warnings = (pymupdf.TOOLS.mupdf_warnings() or "").lower()
        if any(word in warnings for word in _IMAGE_DAMAGE_WARNING_WORDS):
            raise ValueError(f"decoder warnings: {warnings[:200]}")
        if uniform:
            return False
        with pymupdf.open("pdf", embedded) as source, pymupdf.open() as out:
            del embedded
            rect = source[0].rect
            target = max(
                max(header.width, header.height) * 72.0 / _IMAGE_PDF_PIXELS_PER_INCH,
                _IMAGE_PDF_MIN_LONG_SIDE_POINTS,
            )
            scale = target / max(rect.width, rect.height)
            page = out.new_page(width=rect.width * scale, height=rect.height * scale)
            page.show_pdf_page(page.rect, source, 0)
            out.save(pdf_path)
        return True
    except Exception as e:
        logger.warning("Could not decode image for OCR (%s): %s", ext, e)
        raise UnreadableFileError(DAMAGED_IMAGE_MESSAGE) from e
    finally:
        # MuPDF keeps decoded images in a process-wide cache. A worker that
        # has read one large image must not go on holding it.
        try:
            pymupdf.TOOLS.store_shrink(100)
        except Exception:  # noqa: BLE001 - freeing a cache must not fail a read
            pass


def extract_text_from_image(
    image_path: str, file_extension: str, report: dict | None = None,
) -> str:
    """Read the text in a PNG or JPEG through the configured OCR service.

    OCR is the only reader an image has, so every way of coming back without
    text raises with the reason instead of returning "": an empty document
    that looks processed tells nobody that the picture was never read. A
    transient OCR outage raises ``OcrUnavailableError`` as it does for a PDF,
    so the task's backoff retries it.

    The image is untrusted: its type and size are checked again here (the
    upload check is not the only way a file reaches a reader) before anything
    is decoded.
    """
    from app.utils import file_validation

    ext = file_extension.lower().lstrip(".")
    if report is None:
        report = {}
    # The file's size first, so a huge one sent by a route with no upload
    # check is refused without being read into memory.
    too_big = file_validation.describe_image_file_size_problem(os.path.getsize(image_path))
    if too_big:
        raise UnreadableFileError(too_big)
    with open(image_path, "rb") as f:
        data = f.read(file_validation.max_image_file_bytes() + 1)
    problem = file_validation.describe_image_problem(data, ext)
    if problem:
        raise UnreadableFileError(problem)
    header = file_validation.image_header(data)
    # The decoder opens the file itself; these bytes are not needed again.
    del data

    fd, pdf_path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    try:
        # A flat-colour picture is not sent on: the OCR service is a vision
        # model, and handed a blank page it writes plausible text rather than
        # nothing. Unlike the PDF precheck this looks at colour, not ink, so
        # pale text on white is still read.
        if not _image_as_single_page_pdf(image_path, ext, header, pdf_path):
            raise UnreadableFileError(IMAGE_BLANK_MESSAGE)
        text = ocr_extract_text_from_pdf(pdf_path, report=report)
    finally:
        try:
            os.unlink(pdf_path)
        except OSError:
            pass

    text = split_ocr_page_markers(text or "")[0]
    if text.strip():
        return text
    if report.get("ocr_skipped"):
        raise DocumentReadError(IMAGE_OCR_NOT_CONFIGURED_MESSAGE)
    if not report.get("ocr_completed"):
        raise DocumentReadError(IMAGE_OCR_REFUSED_MESSAGE)
    raise DocumentReadError(IMAGE_NO_TEXT_MESSAGE)


def extract_text_from_file(file_path: str, file_extension: str) -> str:
    """Extract text from a file based on its extension.

    This is the primary entry point used by document_tasks.
    """
    file_extension = file_extension.lower().lstrip(".")

    try:
        if file_extension == "pdf":
            # Same flow — and same hidden-text scrub — as the markers
            # variant; only the page offsets are dropped here. A transient
            # OCR outage still propagates unwrapped through the
            # ``ConnectionError`` clause below so the task layer retries it
            # rather than seeing a ``DocumentReadError`` its ``autoretry_for``
            # never matches (VANDALIZER-BACKEND-1F).
            return _extract_pdf_text_and_markers(file_path)[0]

        elif file_extension in ("html", "htm"):
            return convert_to_markdown(file_path, keep_data_uris=False)

        elif file_extension in ("png", "jpg", "jpeg"):
            # OCR is the only reader an image has; this raises with the
            # reason when it returns no text (#1289).
            return extract_text_from_image(file_path, file_extension)

        elif file_extension in ("txt", "md", "csv", "json", "xml", "log"):
            # Through the gated reader rather than a strict utf-8 open: a
            # binary named report.txt used to fail with a raw codec error
            # while report.dat got the actionable refusal, and a legacy
            # cp1252 .txt failed outright instead of decoding.
            return read_text_file(file_path, file_extension)

        elif file_extension == "xlsx":
            return extract_text_from_xlsx(file_path)

        elif file_extension == "docx":
            # Same reader as upload ingestion (document_tasks) — a chat
            # attachment must not read differently from the uploaded copy.
            body = read_docx_markdown(file_path)
            extras = extract_docx_extras(file_path)
            return (body.rstrip() + "\n\n" + extras) if extras else body

        elif file_extension in ("doc", "xls", "pptx", "ppt"):
            return convert_to_markdown(file_path, keep_data_uris=False)

        elif file_extension in ("py", "js", "java", "cpp", "c", "h", "css", "sql"):
            return read_text_file(file_path, file_extension)

        else:
            try:
                text = convert_to_markdown(file_path, keep_data_uris=False)
            except DocumentReadError:
                # The archive/executable interception: authoritative, not a
                # cue to try the text reader on the same bytes.
                raise
            except Exception:
                # Unknown extension MarkItDown refused. The gated reader is
                # the last resort: it decodes real text (any of the cascade's
                # encodings) and refuses binaries with an actionable message.
                # latin-1 used to be the terminal step here bare — it cannot
                # raise on any byte sequence, so any unrecognized *binary*
                # decoded "successfully", was stored as raw_text, chunked,
                # embedded, and answered from.
                return read_text_file(file_path, file_extension)
            # MarkItDown's plain-text converter accepts a file whenever
            # charset detection assigns it *any* charset, so its "success" on
            # an unknown extension is no more proof of text than latin-1's
            # was. Same gate as the text reader, on the converted output.
            if _looks_like_binary(text):
                _refuse_binary(file_path, file_extension)
            return text

    except FileNotFoundError:
        # A missing source file (deleted mid-processing, retention sweep, or a
        # stale/relative path) is benign — there is nothing to extract. Return
        # empty text rather than a placeholder that would masquerade as content,
        # and log at warning so it doesn't page Sentry as a fault.
        logger.warning("Source file not found for extraction: %s", file_path)
        return ""

    except ConnectionError:
        # ``OcrUnavailableError`` (a ConnectionError subclass) re-raised above
        # must reach the task layer as itself, not as a DocumentReadError.
        raise

    except DocumentReadError:
        # Already carries a user-facing message (e.g. the binary-content
        # refusal above) — re-wrapping would just prefix it with a second
        # "Could not read this file:".
        raise

    except Exception as e:
        # Raise instead of returning an error string: a returned
        # "[Error extracting content: …]" is non-empty, so it sailed past the
        # empty-text guard, was token-counted, chunked, and embedded into
        # ChromaDB as the document's entire content — the document showed as
        # processed and chat answered confidently from a one-line error
        # message. A reader crash must fail the document visibly.
        logger.error("Error extracting text from %s: %s", file_path, e)
        raise DocumentReadError(
            f"Could not read this {file_extension or 'file'}: {e!s}"
        ) from e
