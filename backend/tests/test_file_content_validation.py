"""Tests for is_valid_file_content — magic byte and zip structure validation."""

import io
import zipfile

import pytest

from app.utils.file_validation import is_valid_file_content


def _make_zip(entries: dict[str, str]) -> bytes:
    """Create an in-memory zip with the given filename->content entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


class TestPDFValidation:
    def test_valid_pdf_header(self):
        data = b"%PDF-1.4 some content here"
        assert is_valid_file_content(data, "pdf") is True

    def test_pdf_header_not_at_byte_zero(self):
        """Some PDFs have a BOM or whitespace before %PDF-."""
        data = b"\xef\xbb\xbf%PDF-1.7 content"
        assert is_valid_file_content(data, "pdf") is True

    def test_random_bytes_not_pdf(self):
        data = b"this is just random text, not a PDF"
        assert is_valid_file_content(data, "pdf") is False

    def test_empty_bytes_not_pdf(self):
        assert is_valid_file_content(b"", "pdf") is False

    def test_extension_case_insensitive(self):
        data = b"%PDF-1.4 content"
        assert is_valid_file_content(data, "PDF") is True
        assert is_valid_file_content(data, ".pdf") is True

    def test_exe_disguised_as_pdf(self):
        """An EXE file renamed to .pdf should be rejected."""
        data = b"MZ\x90\x00" + b"\x00" * 1000
        assert is_valid_file_content(data, "pdf") is False


class TestDOCXValidation:
    def test_valid_docx(self):
        data = _make_zip({"word/document.xml": "<doc/>", "[Content_Types].xml": "<types/>"})
        assert is_valid_file_content(data, "docx") is True

    def test_zip_without_word_dir(self):
        """A valid zip but without word/ entries is not a real DOCX."""
        data = _make_zip({"readme.txt": "hello"})
        assert is_valid_file_content(data, "docx") is False

    def test_not_a_zip(self):
        assert is_valid_file_content(b"not a zip file", "docx") is False

    def test_wrong_magic_bytes(self):
        """Starts with something other than PK header."""
        assert is_valid_file_content(b"\x00\x00\x00\x00", "docx") is False


class TestXLSXValidation:
    def test_valid_xlsx(self):
        data = _make_zip({"xl/worksheets/sheet1.xml": "<ws/>", "[Content_Types].xml": "<types/>"})
        assert is_valid_file_content(data, "xlsx") is True

    def test_zip_without_xl_dir(self):
        data = _make_zip({"readme.txt": "hello"})
        assert is_valid_file_content(data, "xlsx") is False

    def test_docx_is_not_xlsx(self):
        """A DOCX file should not pass xlsx validation."""
        data = _make_zip({"word/document.xml": "<doc/>"})
        assert is_valid_file_content(data, "xlsx") is False


class TestUnsupportedExtensions:
    def test_xls_returns_false(self):
        """is_valid_file_content only checks pdf/docx/xlsx, not xls."""
        assert is_valid_file_content(b"\xd0\xcf\x11\xe0", "xls") is False

    def test_html_returns_false(self):
        assert is_valid_file_content(b"<html></html>", "html") is False


# ---------------------------------------------------------------------------
# Text formats: intake accepts what the reader can read (#1288)
# ---------------------------------------------------------------------------


class TestTextEncodings:
    """A .csv/.txt/.md is accepted when the reader's decode ladder reads it."""

    def test_tableau_utf16_tab_separated_export_is_accepted(self):
        text = "Category\tAmount\n" + "".join(f"Row {i}\t{i}\n" for i in range(200))
        data = text.encode("utf-16")  # BOM + native order, as Tableau writes
        assert data[:2] in (b"\xff\xfe", b"\xfe\xff")
        assert is_valid_file_content(data, "csv") is True

    def test_cp1252_csv_from_excel_on_windows_is_accepted(self):
        data = "Name,Place\nRenée,Café “Luna”\n".encode("cp1252")
        with pytest.raises(UnicodeDecodeError):
            data.decode("utf-8")
        assert is_valid_file_content(data, "csv") is True

    @pytest.mark.parametrize("offset", [8190, 8191])
    def test_utf8_character_across_the_old_8k_boundary_is_accepted(self, offset):
        # An en dash is three bytes; it used to be cut in half at byte 8,192.
        data = b"a" * offset + "–".encode() + b",tail\n"
        with pytest.raises(UnicodeDecodeError):
            data[:8192].decode("utf-8")
        assert is_valid_file_content(data, "csv") is True

    def test_utf16_with_bom_and_mostly_non_latin_text_is_accepted(self):
        # Few NUL bytes, so only the byte-order mark says it is UTF-16.
        data = ("名前\t金額\n" + "東京都\t千\n" * 100).encode("utf-16")
        assert is_valid_file_content(data, "csv") is True

    @pytest.mark.parametrize("ext", ["csv", "txt", "md"])
    def test_plain_utf8_and_empty_files_stay_accepted(self, ext):
        assert is_valid_file_content("a,b\n1,2\n".encode(), ext) is True
        assert is_valid_file_content(b"", ext) is True

    @pytest.mark.parametrize("ext", ["csv", "txt", "md"])
    def test_binary_content_is_still_refused(self, ext):
        import random

        rng = random.Random(1288)
        data = bytes(rng.randrange(256) for _ in range(20_000))
        assert is_valid_file_content(data, ext) is False

    def test_pdf_named_csv_is_still_refused(self):
        import zlib

        body = zlib.compress(bytes(range(256)) * 200)
        data = b"%PDF-1.7\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + body * 4
        assert is_valid_file_content(data, "csv") is False

    def test_intake_agrees_with_the_reader(self, tmp_path):
        from app.services.document_readers import (
            extract_sheet_json_from_csv,
            read_text_file,
        )

        data = "Category\tAmount\nSalaries\t1,200\nCafé\t300\n".encode("utf-16")
        assert is_valid_file_content(data, "csv") is True
        path = tmp_path / "tableau.csv"
        path.write_bytes(data)

        assert read_text_file(str(path), "csv").startswith("Category\tAmount")
        sheet = extract_sheet_json_from_csv(str(path))["sheets"][0]
        assert sheet["headers"] == ["Category", "Amount"]
        assert sheet["rows"] == [["Salaries", "1,200"], ["Café", "300"]]


class TestUnreadableTextMessage:
    def test_csv_message_names_the_fix(self):
        from app.utils.file_validation import unreadable_text_message

        assert unreadable_text_message("csv") == (
            "This CSV isn't in a text encoding Vandalizer can read. "
            "Save it as CSV UTF-8 and upload again."
        )

    def test_other_text_files_name_their_extension(self):
        from app.utils.file_validation import unreadable_text_message

        assert ".txt file" in unreadable_text_message(".TXT")


class TestUtf16BomIsNotAFreePass:
    def test_binary_behind_a_utf16_bom_is_refused(self):
        import random

        rng = random.Random(7)
        # Control characters and NULs once decoded: not text in any encoding.
        body = bytes(rng.randrange(0, 9) for _ in range(20_000))
        assert is_valid_file_content(b"\xff\xfe" + body, "txt") is False

    def test_odd_length_binary_behind_a_bom_is_refused(self):
        import random

        rng = random.Random(8)
        body = bytes(rng.randrange(256) for _ in range(20_001))
        assert is_valid_file_content(b"\xff\xfe" + body, "csv") is False
