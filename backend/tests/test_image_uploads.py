"""Image uploads (PNG/JPG) and the export hint for Apple formats (#1289).

A tester's PNG chart and Apple Numbers file were both refused with the generic
"unsupported file type". Images are now accepted and read through the OCR
service; Apple formats are still refused, with the export to use.

Images are untrusted input, so most of this file is about what is refused: a
file that is not the image its name claims, an image that would exhaust memory
when decoded, and an image OCR reads nothing from (which must fail with the
reason, never store an empty document that looks processed). OCR is mocked
throughout; no test here talks to a service or a database.
"""

from __future__ import annotations

import base64
import re
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pymupdf
import pytest

from app.config import Settings
from app.services import document_readers as dr
from app.services.document_readers import DocumentReadError, UnreadableFileError
from app.utils import file_validation as fv
from app.utils.file_validation import (
    ALLOWED_EXTS,
    APPLE_EXPORT_HINTS,
    DEFAULT_MAX_IMAGE_MEGAPIXELS,
    IMAGE_EXTS,
    MAX_IMAGE_SIDE,
    ImageHeader,
    apple_export_hint,
    describe_image_problem,
    image_header,
    image_size,
    is_allowed_file,
    is_valid_file_content,
)


def _chart(fmt: str, width: int = 400, height: int = 200) -> bytes:
    """A small white image with dark text on it, as PNG or JPEG bytes."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        page.insert_text((20, 60), "Awards FY24: 412", fontsize=24)
        return page.get_pixmap().tobytes(fmt)


def _blank(fmt: str = "png") -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    return pix.tobytes(fmt)


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def _png_declaring(width: int, height: int, depth: int = 8, colour_type: int = 2) -> bytes:
    """A tiny, well-formed PNG whose header claims the given dimensions."""
    header = struct.pack(">IIBBBBB", width, height, depth, colour_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(b"\x00" * 64)) + _png_chunk(b"IEND", b"")
    )


def _frame_header_at(data: bytes) -> int:
    # The frame header (baseline, extended or progressive) of a 3-channel image.
    found = re.search(rb"\xff[\xc0-\xc2]\x00\x11\x08", data)
    assert found, "no JPEG frame header in the fixture"
    return found.start()


def _jpeg_declaring(width: int, height: int, source: bytes | None = None) -> bytes:
    """A real JPEG with the dimensions in its frame header overwritten."""
    data = bytearray(source or _chart("jpeg"))
    at = _frame_header_at(bytes(data))
    data[at + 5:at + 9] = struct.pack(">HH", height, width)
    return bytes(data)


def _small_jpeg() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    return pix.tobytes("jpeg")


def _wrapped_jpeg(marker: int, hidden_size: tuple[int, int] = (12_000, 12_000)) -> bytes:
    """A complete JPEG of ``hidden_size`` tucked inside a pseudo-segment.

    ``FF <marker>`` and a two-byte length covering the whole hidden image come
    first, then a decoy 8 x 8 frame header. A parser that steps over the
    pseudo-segment reports 8 x 8; a decoder that does not honour the "length"
    (libjpeg treats ``FF 00`` as a stuffed byte and keeps scanning) decodes
    the hidden image. With marker 0x00 this is the 677-byte file that got a
    144-megapixel decode past the first version of the bound (#1329 review).
    """
    small = _small_jpeg()
    at = _frame_header_at(small)
    decoy = _jpeg_declaring(8, 8, small)[at:at + 19]
    hidden = _jpeg_declaring(*hidden_size, small)[2:]
    return (
        b"\xff\xd8\xff" + bytes([marker]) + struct.pack(">H", len(hidden) + 2)
        + hidden + decoy + b"\xff\xd9"
    )


def _decoder_size(data: bytes, ext: str) -> tuple[int, int] | None:
    """What MuPDF's decoder says the size is, from the header; None if it refuses."""
    try:
        with pymupdf.open(stream=data, filetype=ext) as doc:
            return dr._decoder_image_size(doc[0])
    except Exception:
        return None


def _segment(marker: int, body: bytes) -> bytes:
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body


def _coloured_text(fmt: str, colour: tuple[float, float, float]) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=80)
        page.insert_text((10, 50), "Total: 412", fontsize=28, color=colour)
        return page.get_pixmap().tobytes(fmt)


PNG = _chart("png")
JPEG = _chart("jpeg")


# ---------------------------------------------------------------------------
# What is accepted
# ---------------------------------------------------------------------------


class TestAllowedTypes:
    def test_png_and_jpeg_are_accepted(self):
        assert IMAGE_EXTS == {"png", "jpg", "jpeg"}
        assert is_allowed_file("dashboard.png")
        assert is_allowed_file("scan.JPG")
        assert is_allowed_file("photo.jpeg")

    @pytest.mark.parametrize("name", ["logo.svg", "anim.gif", "photo.webp", "scan.tiff", "photo.heic", "icon.bmp"])
    def test_no_other_image_type_is_accepted(self, name):
        """SVG above all: it is a script-capable document, not a picture."""
        assert not is_allowed_file(name)

    def test_the_types_accepted_before_are_all_still_accepted(self):
        assert ALLOWED_EXTS - IMAGE_EXTS == {"pdf", "doc", "docx", "xlsx", "xls", "csv", "txt", "md"}

    def test_real_images_pass_the_content_check(self):
        assert is_valid_file_content(PNG, "png")
        assert is_valid_file_content(JPEG, "jpg")
        assert is_valid_file_content(JPEG, ".JPEG")
        assert describe_image_problem(PNG, "png") is None

    def test_existing_content_checks_are_unchanged(self):
        assert is_valid_file_content(b"%PDF-1.4 content", "pdf")
        assert not is_valid_file_content(PNG, "pdf")
        assert is_valid_file_content(b"a,b\n1,2\n", "csv")
        assert not is_valid_file_content(b"MZ\x90\x00" + b"\x00" * 64, "docx")


# ---------------------------------------------------------------------------
# Content must be the image the name claims
# ---------------------------------------------------------------------------


class TestContentMustMatch:
    @pytest.mark.parametrize("data", [
        b"<html><script>alert(1)</script></html>",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"%PDF-1.4\n",
        b"GIF89a" + b"\x00" * 32,
        b"MZ\x90\x00" + b"\x00" * 64,
        b"",
    ])
    def test_non_image_bytes_named_png_are_refused(self, data):
        assert not is_valid_file_content(data, "png")
        assert not is_valid_file_content(data, "jpg")
        assert describe_image_problem(data, "png") == fv.MISMATCHED_CONTENT_MESSAGE

    def test_a_jpeg_named_png_is_told_how_to_fix_it(self):
        assert not is_valid_file_content(JPEG, "png")
        assert describe_image_problem(JPEG, "png") == (
            "This file is a JPEG image named .png. Rename it to end in .jpg and upload again."
        )

    def test_a_png_named_jpg_is_told_how_to_fix_it(self):
        assert describe_image_problem(PNG, "jpeg") == (
            "This file is a PNG image named .jpeg. Rename it to end in .png and upload again."
        )

    def test_a_signature_with_no_header_is_damaged(self):
        assert describe_image_problem(b"\x89PNG\r\n\x1a\n", "png") == fv.DAMAGED_IMAGE_MESSAGE
        assert describe_image_problem(b"\xff\xd8\xff\xe0\x00\x10JFIF", "jpg") == fv.DAMAGED_IMAGE_MESSAGE


# ---------------------------------------------------------------------------
# Decompression bombs
# ---------------------------------------------------------------------------


class TestDimensionBound:
    def test_sizes_are_read_from_the_header(self):
        assert image_size(PNG) == (400, 200)
        assert image_size(JPEG) == (400, 200)

    def test_a_small_file_declaring_huge_dimensions_is_refused(self):
        bomb = _png_declaring(60_000, 60_000)
        assert len(bomb) < 200
        assert not is_valid_file_content(bomb, "png")
        message = describe_image_problem(bomb, "png")
        assert message is not None and "60,000 × 60,000 pixels" in message
        assert f"{DEFAULT_MAX_IMAGE_MEGAPIXELS} megapixels" in message

    def test_a_jpeg_declaring_huge_dimensions_is_refused(self):
        message = describe_image_problem(_jpeg_declaring(65_000, 65_000), "jpg")
        assert message is not None and "65,000 × 65,000 pixels" in message

    def test_a_long_thin_strip_is_refused_by_its_side(self):
        strip = _png_declaring(MAX_IMAGE_SIDE + 1, 10)
        assert (MAX_IMAGE_SIDE + 1) * 10 < DEFAULT_MAX_IMAGE_MEGAPIXELS * 1_000_000
        assert describe_image_problem(strip, "png") is not None

    def test_the_default_bound_is_25_megapixels(self):
        assert DEFAULT_MAX_IMAGE_MEGAPIXELS == 25
        assert Settings(jwt_secret_key="s").max_image_megapixels == 25
        # A 5K screenshot and a current phone's default photo are within it.
        assert describe_image_problem(_png_declaring(5120, 2880), "png") is None
        assert describe_image_problem(_png_declaring(5712, 4284), "png") is None
        # A 50-megapixel photo is not.
        message = describe_image_problem(_png_declaring(8160, 6120), "png")
        assert message is not None and "25 megapixels" in message

    def test_the_bound_is_a_deployment_setting(self):
        photo = _png_declaring(8160, 6120)
        with patch.object(fv, "max_image_megapixels", return_value=50):
            assert describe_image_problem(photo, "png") is None
        with patch.object(fv, "max_image_megapixels", return_value=10):
            message = describe_image_problem(_png_declaring(5120, 2880), "png")
        assert message is not None and "10 megapixels" in message

    def test_the_setting_is_read_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("MAX_IMAGE_MEGAPIXELS", "40")
        assert fv.max_image_megapixels() == 40
        monkeypatch.setenv("MAX_IMAGE_MEGAPIXELS", "0")
        assert fv.max_image_megapixels() == DEFAULT_MAX_IMAGE_MEGAPIXELS

    def test_a_16_bit_image_gets_half_the_pixels(self):
        """Memory is what the bound protects, and 16 bits per channel doubles it."""
        deep = _png_declaring(4000, 4000, depth=16, colour_type=6)
        assert image_header(deep) == ImageHeader(4000, 4000, 4, 2)
        message = describe_image_problem(deep, "png")
        assert message is not None and "16 bits per channel" in message
        assert describe_image_problem(_png_declaring(4000, 4000, depth=8, colour_type=6), "png") is None
        assert describe_image_problem(_png_declaring(3500, 3500, depth=16, colour_type=6), "png") is None

    def test_an_image_file_larger_than_its_decoded_bound_is_refused(self):
        """Megabytes of padding ride along in memory while the image is read."""
        padded = _png_declaring(10, 10) + b"\x00" * 4_100_000
        assert describe_image_problem(padded, "png") is None
        with patch.object(fv, "max_image_megapixels", return_value=1):
            message = describe_image_problem(padded, "png")
        assert message is not None and "This image file is 4 MB" in message and "(4 MB)" in message

    def test_the_reader_refuses_an_oversized_file_before_reading_it(self, tmp_path):
        """A route with no upload check can hand the reader a file of any size."""
        path = tmp_path / "padded.png"
        path.write_bytes(_png_declaring(10, 10) + b"\x00" * 4_100_000)
        with patch.object(fv, "max_image_megapixels", return_value=1), \
             patch("builtins.open") as opened, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError, match="This image file is 4 MB"):
                dr.extract_text_from_image(str(path), "png")
        opened.assert_not_called()
        ocr.assert_not_called()

    def test_a_png_with_an_impossible_header_is_damaged(self):
        assert describe_image_problem(_png_declaring(100, 100, depth=3), "png") == fv.DAMAGED_IMAGE_MESSAGE
        assert describe_image_problem(_png_declaring(100, 100, colour_type=5), "png") == fv.DAMAGED_IMAGE_MESSAGE

    def test_zero_dimensions_are_damaged(self):
        assert describe_image_problem(_png_declaring(0, 100), "png") == fv.DAMAGED_IMAGE_MESSAGE

    def test_the_reader_refuses_an_oversized_image_before_decoding(self, tmp_path):
        """The upload check is not the only way a file reaches the reader."""
        path = tmp_path / "bomb.png"
        path.write_bytes(_png_declaring(60_000, 60_000))
        with patch.object(pymupdf, "open") as opened, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError, match="larger than"):
                dr.extract_text_from_image(str(path), "png")
        opened.assert_not_called()
        ocr.assert_not_called()


# ---------------------------------------------------------------------------
# The header parser must never see a smaller image than the decoder does
# ---------------------------------------------------------------------------


BYPASS = _wrapped_jpeg(0x00)


def _header_variants() -> list[tuple[str, bytes, str]]:
    """Well-formed and malformed files that reach a frame header by different routes."""
    small = _small_jpeg()
    body = small[2:]
    exif = b"Exif\x00\x00MM\x00\x2a\x00\x00\x00\x08" + struct.pack(">HHHIHHI", 1, 0x0112, 3, 1, 6, 0, 0)
    dense = bytearray(small)
    jfif = dense.index(b"JFIF\x00")
    dense[jfif + 7:jfif + 12] = b"\x01\xff\xff\xff\xff"  # 65,535 dots per inch
    variants = [
        ("plain jpeg", small, "jpg"),
        ("chart jpeg", JPEG, "jpg"),
        ("chart png", PNG, "png"),
        ("blank png", _blank(), "png"),
        ("jpeg at an extreme density", bytes(dense), "jpg"),
        ("jpeg with exif orientation", b"\xff\xd8" + _segment(0xE1, exif) + body, "jpg"),
        ("jpeg with a comment", b"\xff\xd8" + _segment(0xFE, b"hello") + body, "jpg"),
        ("jpeg with app segments", b"\xff\xd8" + _segment(0xE2, b"x" * 500) + _segment(0xEF, b"") + body, "jpg"),
        ("jpeg with padding", b"\xff\xd8" + b"\xff" * 4 + body, "jpg"),
        ("jpeg declaring 12000 square", _jpeg_declaring(12_000, 12_000, small), "jpg"),
        ("decoy header first", b"\xff\xd8" + _jpeg_declaring(8, 8, small)[_frame_header_at(small):][:19] + body, "jpg"),
        ("stray bytes", b"\xff\xd8" + b"\x00\x01\x02" + body, "jpg"),
        ("second start marker", b"\xff\xd8\xff\xd8" + body, "jpg"),
        ("restart marker", b"\xff\xd8\xff\xd0" + body, "jpg"),
        ("TEM marker", b"\xff\xd8\xff\x01" + body, "jpg"),
        ("stuffed byte, short", b"\xff\xd8\xff\x00\x00\x02" + body, "jpg"),
        ("number-of-lines segment", b"\xff\xd8" + _segment(0xDC, b"\x40\x00") + body, "jpg"),
        ("png declaring 60000 square", _png_declaring(60_000, 60_000), "png"),
    ]
    variants += [(f"wrapped in FF {marker:02X}", _wrapped_jpeg(marker, (600, 500)), "jpg") for marker in range(256)]
    return variants


class TestParserAgreesWithDecoder:
    def test_the_bypass_file_is_what_the_review_described(self):
        """Small, and the decoder really does see the hidden 144-megapixel image."""
        assert len(BYPASS) < 1000
        assert _decoder_size(BYPASS, "jpg") == (12_000, 12_000)

    def test_the_parser_never_reports_a_size_the_decoder_disagrees_with(self):
        """Either the parser has no answer (the file is refused), or it has the
        decoder's answer, or the decoder itself refuses the file. A size the
        decoder reads differently is a way past the bound."""
        accepted = 0
        for name, data, ext in _header_variants():
            parsed = image_size(data)
            if parsed is None:
                continue
            accepted += 1
            # None from the decoder means it refuses the file from its header
            # (a second frame header, say), which the reader reports as damaged.
            assert _decoder_size(data, ext) in (parsed, None), name
        assert accepted >= 10  # the well-formed ones are not all being refused

    def test_ordinary_headers_are_still_read(self):
        named = {name: (data, ext) for name, data, ext in _header_variants()}
        for name in ("plain jpeg", "jpeg at an extreme density", "jpeg with exif orientation",
                     "jpeg with a comment", "jpeg with app segments", "jpeg with padding"):
            data, ext = named[name]
            assert image_size(data) == (40, 30), name
            assert describe_image_problem(data, ext) is None, name

    @pytest.mark.parametrize("marker", [0x00, 0x01, 0xD0, 0xD7, 0xD8, 0xD9, 0xDC, 0xDE, 0xDF, 0xF0, 0xFD, 0x02, 0xBF, 0xC8])
    def test_a_pseudo_segment_before_the_frame_header_is_refused(self, marker):
        data = _wrapped_jpeg(marker)
        assert image_size(data) is None
        assert describe_image_problem(data, "jpg") == fv.DAMAGED_IMAGE_MESSAGE
        assert not is_valid_file_content(data, "jpg")

    def test_the_decoder_size_is_in_pixels_whatever_density_the_file_declares(self):
        named = {name: data for name, data, _ in _header_variants()}
        assert _decoder_size(named["jpeg at an extreme density"], "jpg") == (40, 30)
        assert _decoder_size(named["jpeg with exif orientation"], "jpg") == (40, 30)


class TestBypassIsRefusedEverywhere:
    @pytest.mark.asyncio
    async def test_at_upload_nothing_is_stored(self):
        from app.services.file_service import upload_document

        with patch("app.services.storage.get_storage") as get_storage, \
             patch("app.services.file_service.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=None)
            with pytest.raises(ValueError, match="damaged or incomplete"):
                await upload_document(
                    blob=base64.b64encode(BYPASS).decode(), filename="chart.jpg",
                    raw_extension="jpg", user=_user(), settings=_settings(),
                )
        get_storage.assert_not_called()

    def test_in_the_reader_before_anything_is_opened(self, tmp_path):
        path = tmp_path / "chart.jpg"
        path.write_bytes(BYPASS)
        with patch.object(pymupdf, "open") as opened, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError):
                dr.extract_text_from_file(str(path), "jpg")
        opened.assert_not_called()
        ocr.assert_not_called()

    def test_the_decoders_own_size_stops_a_file_the_parser_was_fooled_by(self, tmp_path):
        """The reader's second check, tested with the parser deliberately
        fooled: it reports the 8 x 8 decoy, as the first version did. The
        decoder reads 12,000 x 12,000 from the header, the two disagree, and
        no pixel is decoded."""
        path = tmp_path / "chart.jpg"
        path.write_bytes(BYPASS)
        with patch.object(fv, "describe_image_problem", return_value=None), \
             patch.object(fv, "image_header", return_value=ImageHeader(8, 8, 3, 1)), \
             patch.object(pymupdf.Page, "get_pixmap") as render, \
             patch.object(pymupdf.Document, "convert_to_pdf") as convert, \
             patch.object(pymupdf, "Pixmap") as decode, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError) as raised:
                dr.extract_text_from_image(str(path), "jpg")
        assert str(raised.value) == fv.DAMAGED_IMAGE_MESSAGE
        for decoder in (render, convert, decode, ocr):
            decoder.assert_not_called()

    def test_the_reader_applies_the_bound_itself(self, tmp_path):
        """Reached by a route with no upload check, an in-format image over
        the bound is still refused before it is opened."""
        path = tmp_path / "big.jpg"
        path.write_bytes(_jpeg_declaring(12_000, 12_000))
        with patch.object(fv, "describe_image_problem", return_value=None), \
             patch.object(pymupdf, "open") as opened:
            with pytest.raises(UnreadableFileError, match="larger than"):
                dr.extract_text_from_image(str(path), "jpg")
        opened.assert_not_called()


# ---------------------------------------------------------------------------
# Reading: text comes from OCR, and "no text" is said out loud
# ---------------------------------------------------------------------------


def _write(tmp_path: Path, data: bytes, name: str) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


class TestImageReading:
    @pytest.mark.parametrize("data,ext", [(PNG, "png"), (JPEG, "jpg"), (JPEG, "jpeg")])
    def test_text_comes_from_the_ocr_service(self, tmp_path, data, ext):
        seen: dict = {}

        def fake_ocr(pdf_path, retries=3, report=None):
            with pymupdf.open(pdf_path) as doc:
                seen["pages"] = doc.page_count
                seen["is_pdf"] = doc.is_pdf
                seen["images"] = doc[0].get_image_info()
                seen["rect"] = doc[0].rect
            report["ocr_completed"] = True
            return "Awards FY24: 412"

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr):
            text = dr.extract_text_from_file(_write(tmp_path, data, f"chart.{ext}"), ext)

        assert text == "Awards FY24: 412"
        # OCR was handed a one-page PDF holding the image at its own size.
        assert seen["is_pdf"] and seen["pages"] == 1
        assert (seen["images"][0]["width"], seen["images"][0]["height"]) == (400, 200)
        assert round(seen["rect"].width) == 192  # 400 px at 150 px per inch

    def test_the_temporary_pdf_is_removed(self, tmp_path):
        paths: list[str] = []

        def fake_ocr(pdf_path, retries=3, report=None):
            paths.append(pdf_path)
            report["ocr_completed"] = True
            return "text"

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr):
            dr.extract_text_from_image(_write(tmp_path, PNG, "c.png"), "png")
        assert paths and not Path(paths[0]).exists()

    def test_page_markers_from_the_ocr_service_are_stripped(self, tmp_path):
        def fake_ocr(pdf_path, retries=3, report=None):
            report["ocr_completed"] = True
            return "<!-- page 1 -->\nAwards: 412"

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr):
            text = dr.extract_text_from_image(_write(tmp_path, PNG, "c.png"), "png")
        assert "<!--" not in text and "Awards: 412" in text

    def test_ocr_returning_nothing_is_an_error_not_an_empty_document(self, tmp_path):
        def fake_ocr(pdf_path, retries=3, report=None):
            report["ocr_completed"] = True
            return "   \n"

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr):
            with pytest.raises(DocumentReadError) as raised:
                dr.extract_text_from_file(_write(tmp_path, PNG, "c.png"), "png")
        assert str(raised.value) == dr.IMAGE_NO_TEXT_MESSAGE
        assert "No readable text was found in this image" in str(raised.value)
        # A better copy or a recovered service may read it: Retry stays offered.
        assert not isinstance(raised.value, UnreadableFileError)

    def test_ocr_not_configured_says_so(self, tmp_path):
        def fake_ocr(pdf_path, retries=3, report=None):
            report["ocr_skipped"] = "unconfigured"
            return ""

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr):
            with pytest.raises(DocumentReadError) as raised:
                dr.extract_text_from_file(_write(tmp_path, JPEG, "c.jpg"), "jpg")
        assert str(raised.value) == dr.IMAGE_OCR_NOT_CONFIGURED_MESSAGE
        assert "no readable text" in str(raised.value)
        assert "not set up" in str(raised.value)

    def test_ocr_rejecting_the_request_says_so(self, tmp_path):
        with patch.object(dr, "ocr_extract_text_from_pdf", return_value=""):
            with pytest.raises(DocumentReadError) as raised:
                dr.extract_text_from_image(_write(tmp_path, PNG, "c.png"), "png")
        assert str(raised.value) == dr.IMAGE_OCR_REFUSED_MESSAGE

    def test_a_blank_image_is_not_sent_to_ocr(self, tmp_path):
        """The OCR service is a vision model: given a blank page it invents text."""
        with patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError) as raised:
                dr.extract_text_from_image(_write(tmp_path, _blank(), "blank.png"), "png")
        ocr.assert_not_called()
        assert "no readable text" in str(raised.value) and "blank" in str(raised.value)

    def test_an_ocr_outage_reaches_the_task_for_its_retry(self, tmp_path):
        from app.services.ocr_client import OcrUnavailableError

        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=OcrUnavailableError("down")):
            with pytest.raises(OcrUnavailableError):
                dr.extract_text_from_file(_write(tmp_path, PNG, "c.png"), "png")

    @pytest.mark.parametrize("colour", [(1, 1, 0), (0.75, 0.9, 1), (1, 0.85, 0.85)])
    @pytest.mark.parametrize("fmt,ext", [("png", "png"), ("jpeg", "jpg")])
    def test_pale_text_on_white_is_still_sent_to_ocr(self, tmp_path, colour, fmt, ext):
        """Yellow on white is nearly white as a grey level; the first version
        called it blank and never asked OCR (#1329 review)."""
        def fake_ocr(pdf_path, retries=3, report=None):
            report["ocr_completed"] = True
            return "Total: 412"

        data = _coloured_text(fmt, colour)
        with patch.object(dr, "ocr_extract_text_from_pdf", side_effect=fake_ocr) as ocr:
            text = dr.extract_text_from_image(_write(tmp_path, data, f"pale.{ext}"), ext)
        assert text == "Total: 412"
        ocr.assert_called_once()

    @pytest.mark.parametrize("fill", [(255, 255, 255), (0, 0, 0), (30, 90, 200)])
    def test_any_flat_colour_is_blank(self, tmp_path, fill):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
        pix.set_rect(pix.irect, fill)
        with patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError, match="looks blank"):
                dr.extract_text_from_image(_write(tmp_path, pix.tobytes("jpeg"), "flat.jpg"), "jpg")
        ocr.assert_not_called()

    def test_the_pdf_blank_check_is_unchanged(self):
        """The image check is separate; PDFs keep the ink test they had."""
        with pymupdf.open() as doc:
            doc.new_page()
            blank_pdf = doc.tobytes()
        with pymupdf.open("pdf", blank_pdf) as doc:
            assert dr._rendered_page_has_ink(doc[0], scanned=False) is False

    def test_a_truncated_jpeg_is_refused_as_damaged(self, tmp_path):
        with patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError) as raised:
                dr.extract_text_from_image(_write(tmp_path, JPEG[: len(JPEG) // 2], "cut.jpg"), "jpg")
        ocr.assert_not_called()
        assert str(raised.value) == fv.DAMAGED_IMAGE_MESSAGE

    def test_a_truncated_png_is_refused_as_damaged(self, tmp_path):
        with patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError) as raised:
                dr.extract_text_from_image(_write(tmp_path, PNG[: len(PNG) // 2], "cut.png"), "png")
        ocr.assert_not_called()
        assert str(raised.value) == fv.DAMAGED_IMAGE_MESSAGE

    def test_html_named_png_never_reaches_a_decoder(self, tmp_path):
        path = _write(tmp_path, b"<html><script>alert(1)</script></html>", "x.png")
        with patch.object(pymupdf, "open") as decode, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError):
                dr.extract_text_from_file(path, "png")
        decode.assert_not_called()
        ocr.assert_not_called()


class TestExtractionTaskStoresTheReason:
    """The task must end in an error state carrying the image message."""

    def _run(self, tmp_path, ocr):
        from app.tasks import document_tasks

        (tmp_path / "u").mkdir()
        (tmp_path / "u" / "DOC.png").write_bytes(PNG)
        db = MagicMock()
        db.smart_document.find_one.return_value = {
            "_id": "oid", "uuid": "DOC", "path": "u/DOC.png", "user_id": "u", "team_id": None,
        }
        db.smart_document.update_one.return_value = MagicMock(matched_count=1)
        with patch.object(document_tasks, "get_sync_db", return_value=db), \
             patch.object(document_tasks, "_notify_document_processing_failed") as notify, \
             patch("app.config.Settings", return_value=SimpleNamespace(upload_dir=str(tmp_path))), \
             patch.object(dr, "ocr_extract_text_from_pdf", side_effect=ocr):
            result = document_tasks.perform_extraction_and_update.apply(
                kwargs={"document_uuid": "DOC", "extension": "png"},
            ).get()
        final = db.smart_document.update_one.call_args_list[-1].args[1]["$set"]
        return result, final, notify

    def test_no_text_marks_the_document_failed_with_the_message(self, tmp_path):
        def ocr(pdf_path, retries=3, report=None):
            report["ocr_completed"] = True
            return ""

        result, final, notify = self._run(tmp_path, ocr)
        assert result == ""
        assert final["task_status"] == "error"
        assert final["raw_text"] == ""
        assert final["error_message"] == dr.IMAGE_NO_TEXT_MESSAGE
        assert final["error_retryable"] is True
        notify.assert_called_once()

    def test_read_text_is_stored(self, tmp_path):
        def ocr(pdf_path, retries=3, report=None):
            report["ocr_completed"] = True
            return "Awards FY24: 412"

        result, final, notify = self._run(tmp_path, ocr)
        assert result == "Awards FY24: 412"
        assert final["raw_text"] == "Awards FY24: 412"
        assert final["error_message"] is None
        assert "num_pages" not in final
        notify.assert_not_called()


# ---------------------------------------------------------------------------
# Upload endpoint behaviour
# ---------------------------------------------------------------------------


def _settings() -> Settings:
    return Settings(max_upload_size_mb=1, upload_dir="/tmp/test-uploads", jwt_secret_key="s", environment="development")


def _user():
    user = MagicMock()
    user.user_id = "testuser"
    return user


async def _upload(data: bytes, filename: str, extension: str | None = None):
    from app.services.file_service import upload_document

    document = MagicMock()
    document.id = "doc-id"
    document.insert = AsyncMock()
    storage = MagicMock()
    storage.write = AsyncMock()
    storage.public_path = MagicMock(return_value="/tmp/test-uploads/testuser/X")
    with patch("app.services.file_service.SmartDocument") as MockDoc, \
         patch("app.services.file_service.record_extraction_dispatch", new_callable=AsyncMock), \
         patch("app.services.storage.get_storage", return_value=storage), \
         patch("app.tasks.upload_tasks.dispatch_upload_tasks", return_value="task-1") as dispatch:
        MockDoc.find_one = AsyncMock(return_value=None)
        MockDoc.return_value = document
        result = await upload_document(
            blob=base64.b64encode(data).decode(), filename=filename,
            raw_extension=extension or filename.rsplit(".", 1)[-1],
            user=_user(), settings=_settings(),
        )
    return result, storage, dispatch, MockDoc


class TestUploadDocument:
    @pytest.mark.asyncio
    async def test_a_png_is_stored_and_queued_for_reading(self):
        result, storage, dispatch, MockDoc = await _upload(PNG, "dashboard.png")
        assert result["complete"] is True
        path, stored = storage.write.await_args.args
        assert path.endswith(".png") and stored == PNG
        assert dispatch.call_args.kwargs["extension"] == "png"
        assert MockDoc.call_args.kwargs["extension"] == "png"

    @pytest.mark.asyncio
    async def test_a_jpeg_is_stored_and_queued_for_reading(self):
        result, _, dispatch, _ = await _upload(JPEG, "Scan.JPG")
        assert result["complete"] is True
        assert dispatch.call_args.kwargs["extension"] == "jpg"

    @pytest.mark.asyncio
    async def test_a_pdf_uploads_as_before(self):
        result, storage, dispatch, _ = await _upload(b"%PDF-1.4\n%%EOF\n", "award.pdf")
        assert result["complete"] is True
        assert dispatch.call_args.kwargs["extension"] == "pdf"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("data,expected", [
        (b"<html><script>alert(1)</script></html>", "File content does not match its extension."),
        (JPEG, "This file is a JPEG image named .png."),
        (_png_declaring(60_000, 60_000), "60,000 × 60,000 pixels"),
    ])
    async def test_a_bad_image_is_refused_and_nothing_is_stored(self, data, expected):
        with patch("app.services.storage.get_storage") as get_storage, \
             patch("app.services.file_service.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=None)
            from app.services.file_service import upload_document

            with pytest.raises(ValueError, match=re.escape(expected)):
                await upload_document(
                    blob=base64.b64encode(data).decode(), filename="chart.png",
                    raw_extension="png", user=_user(), settings=_settings(),
                )
        get_storage.assert_not_called()

    @pytest.mark.asyncio
    async def test_an_image_over_the_size_limit_is_refused_like_any_file(self):
        from app.services.file_service import upload_document

        with pytest.raises(ValueError, match="too large"):
            await upload_document(
                blob="A" * 1_500_000, filename="huge.png", raw_extension="png",
                user=_user(), settings=_settings(),
            )

    @pytest.mark.asyncio
    async def test_svg_is_refused_with_the_generic_message(self):
        from app.services.file_service import upload_document

        with pytest.raises(ValueError, match="File type 'svg' is not allowed."):
            await upload_document(
                blob=base64.b64encode(b"<svg/>").decode(), filename="logo.svg",
                raw_extension="svg", user=_user(), settings=_settings(),
            )


# ---------------------------------------------------------------------------
# Apple formats
# ---------------------------------------------------------------------------


class TestAppleExportHint:
    def test_numbers_gets_the_instruction_from_the_issue(self):
        assert apple_export_hint("Budget.numbers") == (
            "Apple Numbers files can't be read. In Numbers, choose "
            "File → Export To → Excel, and upload the .xlsx."
        )

    @pytest.mark.parametrize("name,words", [
        ("Narrative.pages", ("Pages", "PDF or Word", ".docx")),
        ("Deck.KEY", ("Keynote", "PDF")),
        ("IMG_0042.heic", ("HEIC", "JPEG or PNG")),
        ("IMG_0042.HEIF", ("HEIF", "JPEG or PNG")),
    ])
    def test_each_apple_format_names_its_export(self, name, words):
        hint = apple_export_hint(name)
        assert hint is not None
        for word in words:
            assert word in hint

    @pytest.mark.parametrize("name", ["setup.exe", "archive.zip", "page.html", "logo.svg", "README", "report.pdf"])
    def test_no_other_type_gets_a_hint(self, name):
        assert apple_export_hint(name) is None

    def test_apple_formats_are_still_refused(self):
        assert not (set(APPLE_EXPORT_HINTS) & ALLOWED_EXTS)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["Budget.numbers", "Narrative.pages", "Deck.key", "IMG_1.heic"])
    async def test_upload_refuses_with_the_hint(self, name):
        from app.services.file_service import upload_document

        with pytest.raises(ValueError) as raised:
            await upload_document(
                blob=base64.b64encode(b"PK\x03\x04").decode(), filename=name,
                raw_extension=name.rsplit(".", 1)[-1], user=_user(), settings=_settings(),
            )
        assert str(raised.value) == apple_export_hint(name)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name,ext", [("script.py", "py"), ("archive.zip", "zip"), ("page.html", "html")])
    async def test_other_unsupported_types_keep_their_message(self, name, ext):
        from app.services.file_service import upload_document

        with pytest.raises(ValueError) as raised:
            await upload_document(
                blob=base64.b64encode(b"data").decode(), filename=name,
                raw_extension=ext, user=_user(), settings=_settings(),
            )
        assert str(raised.value) == f"File type '{ext}' is not allowed."

    def test_the_frontend_gives_the_same_hints(self):
        source = (
            Path(__file__).resolve().parents[2] / "frontend" / "src" / "utils" / "fileTypes.ts"
        ).read_text(encoding="utf-8")
        block = re.search(r"APPLE_EXPORT_HINTS[^=]*=\s*\{(.*?)\n\}", source, re.S)
        assert block, "APPLE_EXPORT_HINTS not found in fileTypes.ts"
        frontend = dict(re.findall(r"^\s*(\w+):\s*\n?\s*\"([^\"]+)\",?\s*$", block.group(1), re.M))
        assert frontend == APPLE_EXPORT_HINTS


# ---------------------------------------------------------------------------
# Serving, mail intake, chat
# ---------------------------------------------------------------------------


class TestServing:
    def test_images_are_served_as_their_own_type_only(self):
        from app.routers.files import MEDIA_TYPES, _resolve_media_type

        assert _resolve_media_type("png", "chart.png") == "image/png"
        assert _resolve_media_type("jpg", "scan.jpg") == "image/jpeg"
        assert _resolve_media_type("JPEG", "scan.jpeg") == "image/jpeg"
        # Nothing a browser would run: no SVG, no HTML, under any extension.
        assert _resolve_media_type("svg", "logo.svg") == "application/octet-stream"
        assert not any("svg" in value or "html" in value for value in MEDIA_TYPES.values())

    def test_a_title_never_makes_a_file_an_image(self):
        """Renaming a file to x.png must not get it served, and shown, as one."""
        from app.routers.files import _resolve_media_type

        assert _resolve_media_type("html", "renamed.png") == "application/octet-stream"
        assert _resolve_media_type("bin", "renamed.JPG") == "application/octet-stream"
        assert _resolve_media_type("", "renamed.jpeg") == "application/octet-stream"
        # The document fallback legacy records rely on is as it was.
        assert _resolve_media_type("html", "Old_Budget.XLS") == "application/vnd.ms-excel"
        assert _resolve_media_type("html", "notes.pdf") == "application/pdf"
        assert _resolve_media_type("html", "notes.txt").startswith("text/plain")
        # A stored docx stays a docx whatever it is renamed to.
        assert "wordprocessingml" in _resolve_media_type("docx", "renamed.png")


class TestMailIntakeStillSkipsImages:
    def test_a_signature_image_is_not_made_a_document(self):
        from app.tasks import m365_tasks

        assert m365_tasks._attachment_rejection("signature.png", PNG) == "unsupported file type .png"
        assert m365_tasks._attachment_rejection("logo.jpg", JPEG) == "unsupported file type .jpg"


def _doc(**kw):
    base = dict(uuid="u1", title="dashboard.png", extension="png", raw_text="Awards FY24: 412",
                text_markers=None, task_status="complete", extraction_nonletter_ratio=None)
    base.update(kw)
    return SimpleNamespace(**base)


class TestChatCaveat:
    def test_the_model_is_told_the_text_came_from_an_image(self):
        from app.services.chat_service import build_document_segments

        segments, _, _, _ = build_document_segments([_doc()])
        assert fv.IMAGE_TEXT_CAVEAT in segments[0].text
        assert "read from an image" in segments[0].text
        assert segments[0].text.rstrip().endswith("Awards FY24: 412")

    def test_other_documents_carry_no_image_note(self):
        from app.services.chat_service import build_document_segments

        segments, _, _, _ = build_document_segments([_doc(title="award.pdf", extension="pdf")])
        assert "image" not in segments[0].text

    def test_the_person_is_told_which_files_are_images(self):
        from app.services.chat_service import image_document_titles

        docs = [
            _doc(), _doc(uuid="u2", title="scan.JPG", extension="JPG"),
            _doc(uuid="u3", title="award.pdf", extension="pdf"),
            _doc(uuid="u4", title="unread.png", raw_text=""),
        ]
        assert image_document_titles(docs) == ["dashboard.png", "scan.JPG"]


# ---------------------------------------------------------------------------
# Costs the dimensions don't show (#1329 second review)
# ---------------------------------------------------------------------------


def _with_profile(*inflated_sizes: int) -> bytes:
    """The chart PNG with one iCCP chunk per size, each inflating to that many bytes."""
    profiles = b"".join(
        _png_chunk(b"iCCP", b"icc\x00\x00" + zlib.compress(b"\x00" * size, 9))
        for size in inflated_sizes
    )
    return PNG[:33] + profiles + PNG[33:]


def _with_scans(count: int) -> bytes:
    """The chart JPEG with ``count`` scans in all (the real one plus empty ones)."""
    extra = b"\xff\xda\x00\x08\x01\x01\x00\x01\x3f\x00\x00" * (count - JPEG.count(b"\xff\xda"))
    return JPEG[:-2] + extra + b"\xff\xd9"


class TestColourProfileBomb:
    def test_an_ordinary_profile_is_accepted(self):
        data = _with_profile(3_000)
        assert describe_image_problem(data, "png") is None
        assert is_valid_file_content(data, "png")

    def test_a_profile_at_the_cap_is_accepted(self):
        assert describe_image_problem(_with_profile(fv.MAX_ICC_PROFILE_BYTES), "png") is None

    def test_a_profile_that_inflates_past_the_cap_is_refused(self):
        data = _with_profile(fv.MAX_ICC_PROFILE_BYTES + 1)
        assert len(data) < 50_000  # the point: tiny file, huge profile
        message = describe_image_problem(data, "png")
        assert message is not None and "colour profile" in message
        assert not is_valid_file_content(data, "png")

    def test_the_check_inflates_no_more_than_the_cap(self):
        """A 4 GB profile is judged from its first few megabytes."""
        data = _with_profile(fv.MAX_ICC_PROFILE_BYTES + 1)
        real = zlib.decompressobj
        sizes: list[int] = []

        class Spy:
            def __init__(self):
                self._d = real()

            def decompress(self, stream, max_length=0):
                sizes.append(max_length)
                return self._d.decompress(stream, max_length)

        with patch.object(fv.zlib, "decompressobj", Spy):
            describe_image_problem(data, "png")
        assert sizes == [fv.MAX_ICC_PROFILE_BYTES + 1]

    def test_a_second_profile_is_refused_without_inflating_it(self):
        assert describe_image_problem(_with_profile(100, 100), "png") is not None

    def test_a_bad_crc_does_not_hide_the_profile(self):
        """MuPDF ignores chunk CRCs, so the check must too."""
        data = bytearray(_with_profile(fv.MAX_ICC_PROFILE_BYTES + 1))
        crc_at = 33 + 8 + int.from_bytes(data[33:37], "big")
        data[crc_at:crc_at + 4] = b"\x00\x00\x00\x00"
        assert describe_image_problem(bytes(data), "png") is not None

    def test_the_reader_refuses_it_before_mupdf_opens_it(self, tmp_path):
        path = _write(tmp_path, _with_profile(fv.MAX_ICC_PROFILE_BYTES + 1), "profile.png")
        with patch.object(pymupdf, "open") as opened, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError, match="colour profile"):
                dr.extract_text_from_file(path, "png")
        opened.assert_not_called()
        ocr.assert_not_called()


class TestJpegScanBomb:
    def test_the_limit_leaves_wide_room_over_real_files(self):
        # Real progressive JPEGs have about 10 scans; a per-coefficient,
        # per-channel progression has 192.
        assert fv.MAX_JPEG_SCANS >= 192

    def test_a_jpeg_at_the_limit_is_accepted(self):
        data = _with_scans(fv.MAX_JPEG_SCANS)
        assert fv._jpeg_scan_count(data) == fv.MAX_JPEG_SCANS
        assert describe_image_problem(data, "jpg") is None

    def test_a_jpeg_over_the_limit_is_refused(self):
        data = _with_scans(fv.MAX_JPEG_SCANS + 1)
        message = describe_image_problem(data, "jpg")
        assert message is not None and f"{fv.MAX_JPEG_SCANS + 1} scans" in message
        assert not is_valid_file_content(data, "jpg")

    def test_fill_bytes_before_a_scan_do_not_hide_it(self):
        data = JPEG[:-2] + b"\xff\xff\xff\xda\x00\x08\x01\x01\x00\x01\x3f\x00\x00" * fv.MAX_JPEG_SCANS + b"\xff\xd9"
        assert describe_image_problem(data, "jpg") is not None

    def test_stuffed_bytes_in_scan_data_are_not_counted(self):
        assert fv._jpeg_scan_count(b"\xff\xd8\xff\xda\x00\x02\xff\x00\xda\xff\xd0\xda\xff\xd9") == 1

    def test_the_reader_refuses_it_before_mupdf_opens_it(self, tmp_path):
        path = _write(tmp_path, _with_scans(10_000), "scans.jpg")
        with patch.object(pymupdf, "open") as opened, \
             patch.object(dr, "ocr_extract_text_from_pdf") as ocr:
            with pytest.raises(UnreadableFileError, match="scans"):
                dr.extract_text_from_file(path, "jpg")
        opened.assert_not_called()
        ocr.assert_not_called()


class TestChatAttachmentReadsOffTheEventLoop:
    @pytest.mark.asyncio
    async def test_add_document_reads_the_file_in_a_worker_thread(self):
        """Decoding an image and waiting on OCR must not block the API's loop."""
        import threading

        from app.routers import chat as chat_router

        loop_thread = threading.get_ident()
        seen: list[int] = []

        def fake_read(path, ext):
            seen.append(threading.get_ident())
            return "Total: 412"

        upload = MagicMock()
        upload.filename = "chart.png"
        upload.read = AsyncMock(return_value=PNG)
        conversation = MagicMock(uuid="conv", file_attachments=[])
        conversation.insert = AsyncMock()
        conversation.save = AsyncMock()
        conversation.add_message = AsyncMock()
        attachment = MagicMock(id="att")
        attachment.insert = AsyncMock()
        with patch.object(chat_router, "ChatConversation", return_value=conversation), \
             patch.object(chat_router, "FileAttachment", return_value=attachment) as MockAttachment, \
             patch.object(chat_router.activity_service, "activity_start", AsyncMock(return_value=MagicMock(id="act"))), \
             patch("app.services.document_readers.extract_text_from_file", side_effect=fake_read):
            result = await chat_router.add_document.__wrapped__(
                request=MagicMock(), files=[upload], current_activity_id=None, user=_user(),
            )
        assert seen and seen[0] != loop_thread
        assert result["success"] is True
        content = MockAttachment.call_args.kwargs["content"]
        assert content.startswith(f"[Note: {fv.IMAGE_TEXT_CAVEAT}]") and content.endswith("Total: 412")
