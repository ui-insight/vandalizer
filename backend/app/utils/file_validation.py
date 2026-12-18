import io
import zipfile
import zlib
from typing import NamedTuple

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

# The most megapixels an image may hold unless the deployment sets
# MAX_IMAGE_MEGAPIXELS. The upload size limit bounds the file, not what it
# expands to: a PNG of a few kilobytes can declare 60,000 x 60,000 pixels and
# take gigabytes to decode. 25 covers a 5K screenshot (14.7) and a current
# phone's default photo (24.5); reading one costs a worker about 0.35 GB, up
# to 0.5 GB for a file built to be the worst case (measured, see the PR for
# #1289), and eight document workers run at once.
DEFAULT_MAX_IMAGE_MEGAPIXELS = 25
# Per side, so a 1 x 25,000,000 strip is refused too.
MAX_IMAGE_SIDE = 20_000
# Decoded bytes allowed per pixel of the bound: an 8-bit RGBA image at the
# pixel bound is the most memory an image may decode to. A 16-bit image takes
# twice as much per pixel, so it gets half the pixels.
_BYTES_PER_PIXEL_AT_BOUND = 4

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"
_IMAGE_FORMAT_NAMES = {"png": "PNG", "jpeg": "JPEG"}
# JPEG frame headers (SOF0-SOF15), which carry the dimensions. 0xC4, 0xC8 and
# 0xCC share the range and are other things (Huffman tables, a reserved
# marker, arithmetic conditioning).
_JPEG_FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}

# The largest colour profile (PNG ``iCCP``) an image may carry once inflated.
# MuPDF inflates the profile as soon as the file is opened, before any size
# check of its own, and a few megabytes of zlib inflate a thousandfold: a
# 4 MB file whose profile became 4 GB took 2.8 GB and 8 seconds just to open
# (#1329 review). Real ICC profiles are kilobytes, the largest a few hundred.
MAX_ICC_PROFILE_BYTES = 4_000_000
# The most scans (SOS markers) a JPEG may hold. A progressive decoder walks
# the whole image once per scan, so tens of thousands of tiny scans make a
# small file take minutes (10,000 took 16 s at 25 megapixels). Ordinary
# progressive JPEGs have about 10 (the most in 814 real files was 14,
# counting embedded thumbnails), and even a progression that splits every
# coefficient of every colour channel into a scan of its own has 192.
MAX_JPEG_SCANS = 200
UNSAFE_IMAGE_MESSAGE = (
    "This image can't be read safely: {reason}. Save or export it again "
    "(for example as a plain, non-progressive JPEG or a PNG without an "
    "embedded colour profile) and upload the new copy."
)

MISMATCHED_CONTENT_MESSAGE = "File content does not match its extension."
DAMAGED_IMAGE_MESSAGE = (
    "This image is damaged or incomplete, so it can't be read. "
    "Save or export it again and upload the new copy."
)

# Formats that look like documents to the person holding them but that only
# Apple's own apps can open. Each gets the export to use instead of the generic
# refusal (#1289). Mirrored in ``frontend/src/utils/fileTypes.ts``;
# ``tests/test_image_uploads.py`` keeps the two the same.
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


class ImageHeader(NamedTuple):
    """What an image's header says it decodes to."""

    width: int
    height: int
    #: Samples per pixel once decoded (a palette counts as RGBA).
    channels: int
    #: Bytes per decoded sample: 2 for 16-bit PNG and 12-bit JPEG, otherwise 1.
    sample_bytes: int

    @property
    def decoded_bytes(self) -> int:
        return self.width * self.height * self.channels * self.sample_bytes


# PNG colour type -> (samples per pixel once decoded, bit depths allowed).
_PNG_COLOUR_TYPES = {
    0: (1, (1, 2, 4, 8, 16)),  # grey
    2: (3, (8, 16)),           # RGB
    3: (4, (1, 2, 4, 8)),      # palette, which may carry transparency
    4: (2, (8, 16)),           # grey + alpha
    6: (4, (8, 16)),           # RGBA
}
# Segments a JPEG may hold between its start and its frame header: APP0-15,
# comment, quantization and Huffman tables, arithmetic conditioning, restart
# interval. Anything else stops the parser (see ``_jpeg_header``).
_JPEG_PRE_FRAME_SEGMENTS = (
    frozenset(range(0xE0, 0xF0)) | {0xFE, 0xDB, 0xC4, 0xCC, 0xDD}
)


def _png_header(data: bytes) -> ImageHeader | None:
    # The signature, then IHDR, which the format requires to be the first
    # chunk: 4-byte length (13), "IHDR", width, height, bit depth, colour type.
    if len(data) < 26 or data[8:16] != b"\x00\x00\x00\x0dIHDR":
        return None
    kind = _PNG_COLOUR_TYPES.get(data[25])
    if kind is None or data[24] not in kind[1]:
        return None
    return ImageHeader(
        int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"),
        kind[0], 2 if data[24] == 16 else 1,
    )


def _jpeg_header(data: bytes) -> ImageHeader | None:
    """A JPEG's frame header, read without decoding, or None when in doubt.

    This must find the same frame header the decoder will, or a file can show
    this parser one size and the decoder another. A decoder forgives a great
    deal on its way to the frame header (stray bytes, stuffed ``FF 00``,
    markers that carry no segment), and each thing it forgives is a place to
    hide a second header: ``FF 00`` followed by a "length" once wrapped a whole
    12,000 x 12,000 JPEG ahead of an 8 x 8 decoy. So nothing is forgiven here.
    Only the segments a header legitimately holds are stepped over, and any
    other byte ends the parse with no answer, which refuses the file.
    """
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # padding before a marker; it has no length to lie with
            i += 1
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2 or i + 2 + length > n:
            return None
        if marker in _JPEG_FRAME_MARKERS:
            # length, precision, height, width, component count
            if length < 8:
                return None
            precision, channels = data[i + 4], data[i + 9]
            if precision not in (8, 12) or channels not in (1, 3, 4):
                return None
            return ImageHeader(
                int.from_bytes(data[i + 7:i + 9], "big"),
                int.from_bytes(data[i + 5:i + 7], "big"),
                channels, 2 if precision > 8 else 1,
            )
        if marker not in _JPEG_PRE_FRAME_SEGMENTS:
            return None
        i += 2 + length
    return None


def image_header(data: bytes) -> ImageHeader | None:
    """What a PNG or JPEG declares about itself, or None when it can't be told.

    Read from the header alone, so the check that follows costs nothing even
    for a file built to exhaust memory when decoded.
    """
    fmt = _image_format(data)
    if fmt == "png":
        return _png_header(data)
    if fmt == "jpeg":
        return _jpeg_header(data)
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) a PNG or JPEG declares, or None."""
    header = image_header(data)
    return (header.width, header.height) if header else None


def max_image_megapixels() -> int:
    """The deployment's image bound (``MAX_IMAGE_MEGAPIXELS``)."""
    try:
        from app.config import Settings

        value = Settings().max_image_megapixels
        # Only a real, positive setting counts; a mocked or malformed one
        # must not lift the bound.
        if type(value) is int and value > 0:
            return value
    except Exception:  # noqa: BLE001 - a settings hiccup keeps the default bound
        pass
    return DEFAULT_MAX_IMAGE_MEGAPIXELS


def describe_image_size_problem(header: ImageHeader) -> str | None:
    """Why an image of these dimensions is too large to decode, or None."""
    megapixels = max_image_megapixels()
    max_pixels = megapixels * 1_000_000
    width, height = header.width, header.height
    if width * height > max_pixels or max(width, height) > MAX_IMAGE_SIDE:
        return (
            f"This image is {width:,} × {height:,} pixels, which is larger than "
            f"Vandalizer reads (up to {megapixels} megapixels, "
            f"{MAX_IMAGE_SIDE:,} pixels on a side). Export a smaller copy and "
            "upload again."
        )
    if header.decoded_bytes > max_pixels * _BYTES_PER_PIXEL_AT_BOUND:
        return (
            f"This image is {width:,} × {height:,} pixels with 16 bits per "
            "channel, which takes more memory to read than Vandalizer allows. "
            "Export it as an 8-bit image, or a smaller copy, and upload again."
        )
    return None


def max_image_file_bytes() -> int:
    """The largest image file that is read at all.

    An image file has no reason to be larger than the pixels it may decode
    to, and whatever else it carries (megabytes of text chunks, say) is held
    in memory beside them while it is read.
    """
    return max_image_megapixels() * _BYTES_PER_PIXEL_AT_BOUND * 1_000_000


def describe_image_file_size_problem(size_bytes: int) -> str | None:
    """Why an image file of this many bytes is too large to read, or None."""
    limit = max_image_file_bytes()
    if size_bytes > limit:
        return (
            f"This image file is {size_bytes / 1_000_000:,.0f} MB, which is larger "
            f"than Vandalizer reads for an image ({limit // 1_000_000} MB). Export a "
            "smaller copy and upload again."
        )
    return None


def _png_profile_too_large(data: bytes) -> bool:
    """True when a PNG has more than one colour profile, or one that inflates
    past ``MAX_ICC_PROFILE_BYTES``.

    Walks the chunks without checking CRCs (MuPDF does not either), and
    inflates each profile here, never more than one byte past the cap, so the
    check costs at most that much memory whatever the file claims.
    """
    i, n = len(_PNG_MAGIC), len(data)
    profiles = 0
    while i + 8 <= n:
        length = int.from_bytes(data[i:i + 4], "big")
        kind = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + length]
        if kind == b"iCCP":
            # The format allows one. A second is refused rather than
            # inflated, so that a file of many small profiles cannot make
            # this check itself the expensive part.
            profiles += 1
            if profiles > 1:
                return True
            # profile name (1-79 bytes), NUL, compression method, zlib stream
            nul = body.find(b"\x00", 0, 80)
            stream = body[nul + 2:] if nul >= 0 else body
            try:
                inflated = zlib.decompressobj().decompress(stream, MAX_ICC_PROFILE_BYTES + 1)
            except zlib.error:
                inflated = b""
            if len(inflated) > MAX_ICC_PROFILE_BYTES:
                return True
        if kind == b"IEND":
            break
        # Every step moves forward by at least the 12-byte chunk frame, so
        # the loop ends within len(data) / 12 steps.
        i += 12 + length
    return False


def _jpeg_scan_count(data: bytes) -> int:
    """Scans (SOS markers) in a JPEG, embedded thumbnails included.

    Reliable without parsing the entropy-coded data: there a literal ``FF``
    byte is always followed by a stuffed ``00`` (or is a restart marker,
    ``D0``-``D7``), so ``FF DA`` only ever occurs as a marker, and fill bytes
    before a marker (``FF FF DA``) still end in it.
    """
    return data.count(b"\xff\xda")


def describe_image_content_problem(data: bytes) -> str | None:
    """Why a PNG or JPEG would cost too much to open or decode, or None.

    These are costs that the dimensions do not show and that the decoder pays
    before, or regardless of, any size check: an inflating colour profile,
    and a progressive JPEG with a great many scans.
    """
    fmt = _image_format(data)
    if fmt == "png" and _png_profile_too_large(data):
        return UNSAFE_IMAGE_MESSAGE.format(
            reason=f"its embedded colour profile expands to more than "
            f"{MAX_ICC_PROFILE_BYTES // 1_000_000} MB",
        )
    if fmt == "jpeg":
        scans = _jpeg_scan_count(data)
        if scans > MAX_JPEG_SCANS:
            return UNSAFE_IMAGE_MESSAGE.format(
                reason=f"it is stored in {scans:,} scans (at most "
                f"{MAX_JPEG_SCANS} are read)",
            )
    return None


def describe_image_problem(data: bytes, extension: str) -> str | None:
    """Why these bytes can't be taken as an image of this type, or None.

    Images are untrusted input, so the extension proves nothing: the leading
    bytes must be the format the name claims, and the declared dimensions must
    be within what the reader will decode. The reader
    (``document_readers.extract_text_from_image``) repeats this and then
    checks the dimensions the decoder itself reports before any pixel is
    decoded, because the reader is reached by paths that skip this check.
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
    too_big = describe_image_file_size_problem(len(data))
    if too_big:
        return too_big
    header = image_header(data)
    if header is None or header.width <= 0 or header.height <= 0:
        return DAMAGED_IMAGE_MESSAGE
    return describe_image_size_problem(header) or describe_image_content_problem(data)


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
