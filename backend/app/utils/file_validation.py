import io
import zipfile

# Pictures of text: charts, dashboard screenshots, scanned forms saved as
# images (#1289). Their text comes from OCR. SVG is deliberately absent: it is
# a script-capable XML document, not a picture, and nothing here sanitizes it.
IMAGE_EXTS = frozenset({"png", "jpg", "jpeg"})
ALLOWED_EXTS = {"pdf", "doc", "docx", "xlsx", "xls", "csv", "txt", "md"} | IMAGE_EXTS
# Plain-text formats: there are no magic bytes to check, only whether the
# bytes decode to text.
TEXT_EXTS = frozenset({"csv", "txt", "md"})
# How much of a text upload the intake check decodes. Even, so a UTF-16
# sample ends on a code-unit boundary.
TEXT_SAMPLE_BYTES = 8 * 1024 * 1024

# What the model is told about text that came from a picture, wherever that
# text is put in front of it.
IMAGE_TEXT_CAVEAT = (
    "This text was read from an image by text recognition (OCR). Letters and "
    "figures may be misread, and a value a chart shows only by the size or "
    "position of a bar, line or point is not in it. When you give a figure "
    "from it, say it was read from an image and should be checked against it."
)

# The most pixels an image may decode to. The upload size limit bounds the
# file, not what it expands to: a PNG of a few kilobytes can declare 60,000 x
# 60,000 pixels and take gigabytes to decode. 50 megapixels covers a current
# phone camera's largest photo (8160 x 6120) and any screenshot.
MAX_IMAGE_PIXELS = 50_000_000
# Per side, so a 1 x 50,000,000 strip is refused too.
MAX_IMAGE_SIDE = 20_000

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"
_IMAGE_FORMAT_NAMES = {"png": "PNG", "jpeg": "JPEG"}
# JPEG frame headers (SOF0-SOF15), which carry the dimensions. 0xC4, 0xC8 and
# 0xCC share the range and are other things (Huffman tables, a reserved
# marker, arithmetic conditioning).
_JPEG_FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}

MISMATCHED_CONTENT_MESSAGE = "File content does not match its extension."
DAMAGED_IMAGE_MESSAGE = (
    "This image is damaged or incomplete, so it can't be read. "
    "Save or export it again and upload the new copy."
)

# Formats that look like documents to the person holding them but that only
# Apple's own apps can open. Each gets the export to use instead of the generic
# refusal (#1289). Mirrored in ``frontend/src/utils/fileTypes.ts``;
# ``tests/test_file_type_parity.py`` keeps the two the same.
APPLE_EXPORT_HINTS = {
    "numbers": (
        "Apple Numbers files can't be read. In Numbers, choose "
        "File → Export To → Excel, and upload the .xlsx."
    ),
    "pages": (
        "Apple Pages files can't be read. In Pages, choose "
        "File → Export To → PDF or Word, and upload the .pdf or .docx."
    ),
    "key": (
        "Apple Keynote files can't be read. In Keynote, choose "
        "File → Export To → PDF, and upload the .pdf."
    ),
    "heic": (
        "HEIC photos can't be read. Open the photo in Preview, choose "
        "File → Export, pick JPEG or PNG, and upload that copy."
    ),
    "heif": (
        "HEIF photos can't be read. Open the photo in Preview, choose "
        "File → Export, pick JPEG or PNG, and upload that copy."
    ),
}


def apple_export_hint(filename: str) -> str | None:
    """The export to use for an Apple-only format, or None for any other file."""
    if "." not in filename:
        return None
    return APPLE_EXPORT_HINTS.get(filename.rsplit(".", 1)[1].lower())


def _image_format(data: bytes) -> str | None:
    """Which accepted image format the leading bytes are, if either."""
    if data.startswith(_PNG_MAGIC):
        return "png"
    if data.startswith(_JPEG_MAGIC):
        return "jpeg"
    return None


def _png_size(data: bytes) -> tuple[int, int] | None:
    # The signature, then IHDR, which the format requires to be the first
    # chunk: 4-byte length, "IHDR", 4-byte width, 4-byte height.
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from a JPEG's frame header, without decoding it."""
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # a fill byte before the marker
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:  # markers with no segment
            i += 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2:
            return None
        if marker in _JPEG_FRAME_MARKERS:
            if i + 9 > n:
                return None
            return (
                int.from_bytes(data[i + 7:i + 9], "big"),
                int.from_bytes(data[i + 5:i + 7], "big"),
            )
        if marker == 0xDA:  # image data began with no frame header before it
            return None
        i += 2 + length
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) a PNG or JPEG declares, or None when it declares none.

    Read from the header alone, so the check that follows costs nothing even
    for a file built to exhaust memory when decoded.
    """
    fmt = _image_format(data)
    if fmt == "png":
        return _png_size(data)
    if fmt == "jpeg":
        return _jpeg_size(data)
    return None


def describe_image_problem(data: bytes, extension: str) -> str | None:
    """Why these bytes can't be taken as an image of this type, or None.

    Images are untrusted input, so the extension proves nothing: the leading
    bytes must be the format the name claims, and the declared dimensions must
    be within what the reader will decode. The reader
    (``document_readers.extract_text_from_image``) repeats this before it
    decodes, for files that reach it some other way.
    """
    ext = extension.lower().lstrip(".")
    claimed = "jpeg" if ext in ("jpg", "jpeg") else ext
    actual = _image_format(data)
    if actual != claimed:
        if actual is None:
            return MISMATCHED_CONTENT_MESSAGE
        rename_to = "png" if actual == "png" else "jpg"
        return (
            f"This file is a {_IMAGE_FORMAT_NAMES[actual]} image named .{ext}. "
            f"Rename it to end in .{rename_to} and upload again."
        )
    size = image_size(data)
    if size is None or size[0] <= 0 or size[1] <= 0:
        return DAMAGED_IMAGE_MESSAGE
    width, height = size
    if width * height > MAX_IMAGE_PIXELS or max(width, height) > MAX_IMAGE_SIDE:
        return (
            f"This image is {width:,} × {height:,} pixels, which is larger than "
            f"Vandalizer reads (up to {MAX_IMAGE_PIXELS // 1_000_000} megapixels, "
            f"{MAX_IMAGE_SIDE:,} pixels on a side). Export a smaller copy and "
            "upload again."
        )
    return None


def unreadable_text_message(extension: str) -> str:
    """What to tell someone whose text file we can't read as text."""
    ext = extension.lower().lstrip(".")
    if ext == "csv":
        return (
            "This CSV doesn't contain text Vandalizer can read. "
            "Save it as CSV UTF-8 and upload again."
        )
    return (
        f"This .{ext} file doesn't contain text Vandalizer can read. "
        "Save it as UTF-8 text and upload again."
    )


def is_allowed_file(filename: str) -> bool:
    if "." not in filename:
        return False
    return filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTS


def is_valid_file_content(data: bytes, extension: str) -> bool:
    ext = extension.lower().lstrip(".")
    header = data[:8192]

    if ext == "pdf":
        return b"%PDF-" in header[:1024]

    if ext in ("doc", "xls"):
        # OLE2 Compound Document format (legacy Microsoft Office)
        return header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")

    if ext in ("docx", "xlsx"):
        if not header.startswith(b"PK\x03\x04"):
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if ext == "docx":
                    return any(name.startswith("word/") for name in zf.namelist())
                if ext == "xlsx":
                    return any(name.startswith("xl/") for name in zf.namelist())
        except Exception:
            return False
        return True

    if ext in IMAGE_EXTS:
        return describe_image_problem(data, ext) is None

    if ext in TEXT_EXTS:
        # The reader's own rule: UTF-8, UTF-16 (Tableau exports) and cp1252
        # (Excel on Windows) are all read downstream. This used to be a strict
        # UTF-8 decode of the first 8 KB, which also refused valid UTF-8
        # whenever a multi-byte character straddled the slice end (#1288).
        # A large upload is judged on its first part: decoding hundreds of
        # megabytes here would multiply the API process's memory.
        from app.services.document_readers import decode_text_bytes

        sample = data[:TEXT_SAMPLE_BYTES]
        complete = len(data) <= TEXT_SAMPLE_BYTES
        return decode_text_bytes(sample, complete=complete) is not None

    return False
