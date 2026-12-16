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
            "This CSV doesn't contain text Vandalizer can read. "
            "Save it as CSV UTF-8 and upload again."
        )

    def test_other_text_files_name_their_extension(self):
        from app.utils.file_validation import unreadable_text_message

        assert ".txt file" in unreadable_text_message(".TXT")


class TestUtf16ByteOrderMark:
    def test_control_characters_behind_a_bom_are_refused(self):
        import random

        rng = random.Random(7)
        # NUL and control characters once decoded: not text in any encoding.
        body = bytes(rng.randrange(0, 9) for _ in range(20_000))
        assert is_valid_file_content(b"\xff\xfe" + body, "txt") is False

    def test_random_bytes_behind_a_bom_are_refused(self):
        import random

        rng = random.Random(8)
        body = bytes(rng.randrange(256) for _ in range(20_001))
        assert is_valid_file_content(b"\xff\xfe" + body, "csv") is False

    def test_bom_does_not_switch_off_the_binary_test_for_other_encodings(self, tmp_path):
        """Not UTF-16 after all (odd length), so it falls to cp1252/latin-1,
        where the byte-level test must still see the binary tail."""
        import random

        from app.services.document_readers import decode_text_bytes

        rng = random.Random(9)
        text = b"plain line of text\n" * 120_000  # 2.28 MB
        tail = bytes(rng.randrange(1, 256) for _ in range(1_100_001))
        data = b"\xff\xfe" + text + tail
        assert len(data) % 2 == 1
        assert decode_text_bytes(data) is None


class TestNonLatinUtf8:
    """UTF-8 is judged on its characters, not on byte values: the bytes of
    Japanese, Cyrillic or Devanagari text overlap the "never printed" set."""

    JAPANESE = (
        "これは日本語のテキストファイルです。研究費の予算について説明します。"
        "ひらがなとカタカナと漢字が含まれています。\n"
    ) * 12

    @pytest.mark.parametrize("ext", ["txt", "csv", "md"])
    def test_japanese_utf8_is_accepted(self, ext):
        data = self.JAPANESE.encode("utf-8")
        assert len(data) > 256
        assert is_valid_file_content(data, ext) is True

    @pytest.mark.parametrize("text", [
        "Отдел управления научными исследованиями и грантами\n" * 20,
        "अनुसंधान प्रशासन विभाग का बजट विवरण\n" * 20,
        "연구 행정 부서 예산 설명서\n" * 30,
        "名前,金額\n" + "東京都,千\n" * 200,
    ])
    def test_other_scripts_are_accepted(self, text):
        assert is_valid_file_content(text.encode("utf-8"), "csv") is True

    def test_the_reader_reads_it_back_unchanged(self, tmp_path):
        from app.services.document_readers import read_text_file

        path = tmp_path / "notes.txt"
        path.write_bytes(self.JAPANESE.encode("utf-8"))
        assert read_text_file(str(path), "txt") == self.JAPANESE

    def test_utf8_bom_is_stripped(self, tmp_path):
        from app.services.document_readers import read_text_file

        path = tmp_path / "bom.csv"
        path.write_bytes(b"\xef\xbb\xbfa,b\n1,2\n")
        assert read_text_file(str(path), "csv") == "a,b\n1,2\n"

    def test_utf8_control_character_soup_is_still_refused(self):
        data = ("\x01\x02\x03\x04 text " * 200).encode("utf-8")
        assert is_valid_file_content(data, "txt") is False


class TestLargeTextUpload:
    def test_only_the_first_sample_is_decoded(self, monkeypatch):
        from app.services import document_readers
        from app.utils import file_validation

        monkeypatch.setattr(file_validation, "TEXT_SAMPLE_BYTES", 1024)
        seen = []
        real = document_readers.decode_text_bytes

        def spy(raw, *, complete=True):
            seen.append((len(raw), complete))
            return real(raw, complete=complete)

        monkeypatch.setattr(document_readers, "decode_text_bytes", spy)

        # The sample ends inside a three-byte character: not an error.
        data = b"a" * 1023 + "–".encode() * 2000
        assert is_valid_file_content(data, "csv") is True
        assert seen == [(1024, False)]

        seen.clear()
        assert is_valid_file_content(b"a,b\n", "csv") is True
        assert seen == [(4, True)]

    def test_large_utf16_sample_ending_mid_pair_is_accepted(self, monkeypatch):
        from app.utils import file_validation

        monkeypatch.setattr(file_validation, "TEXT_SAMPLE_BYTES", 1024)
        data = ("Category\tAmount\n" + "😀\t1\n" * 2000).encode("utf-16")
        assert is_valid_file_content(data, "csv") is True

    def test_a_truncated_character_at_the_real_end_is_not_utf8(self):
        from app.services.document_readers import decode_text_bytes

        data = "x" * 300 + "–"
        cut = data.encode("utf-8")[:-1]
        # As a whole file it is not valid UTF-8 (it falls through to cp1252);
        # as the start of a longer one the cut is expected.
        assert decode_text_bytes(cut, complete=False) == "x" * 300
        assert decode_text_bytes(cut) != "x" * 300


class TestUtf16WithoutByteOrderMark:
    TEXT = "Category\tAmount\r\n" + "Salaries\t1,200\r\n" * 60

    def test_is_still_read(self, tmp_path):
        from app.services.document_readers import read_text_file

        data = self.TEXT.encode("utf-16-le")
        assert is_valid_file_content(data, "csv") is True
        path = tmp_path / "nobom.csv"
        path.write_bytes(data)
        assert read_text_file(str(path), "csv") == self.TEXT

    def test_sample_of_a_longer_file_is_accepted(self, monkeypatch):
        from app.utils import file_validation

        monkeypatch.setattr(file_validation, "TEXT_SAMPLE_BYTES", 1024)
        assert is_valid_file_content(self.TEXT.encode("utf-16-le"), "csv") is True
