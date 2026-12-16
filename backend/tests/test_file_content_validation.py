"""Tests for is_valid_file_content — magic byte and zip structure validation."""

import io
import zipfile

import pytest

from app.utils.file_validation import is_valid_file_content


def _read(tmp_path, data: bytes, ext: str = "csv") -> str | None:
    """What the reader makes of ``data``; ``None`` when it refuses the file."""
    from app.services.document_readers import UnreadableFileError, read_text_file

    path = tmp_path / f"upload.{ext}"
    path.write_bytes(data)
    try:
        return read_text_file(str(path), ext)
    except UnreadableFileError:
        return None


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

    def test_cp1252_csv_from_excel_on_windows_is_accepted(self, tmp_path):
        text = "Name,Place\nRenée,Café “Luna”\n"
        data = text.encode("cp1252")
        with pytest.raises(UnicodeDecodeError):
            data.decode("utf-8")
        assert is_valid_file_content(data, "csv") is True
        # Accepted and read as what it says, curly quotes included.
        assert _read(tmp_path, data) == text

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


# ---------------------------------------------------------------------------
# Review findings on #1288: the reader judges the whole file, a byte-order
# mark has to be borne out, and big-endian UTF-16 is read in its own order.
# ---------------------------------------------------------------------------


@pytest.fixture
def small_sniff(monkeypatch):
    """Shrink the reader's 1 MB head/tail samples so small inputs cross them."""
    from app.services import document_readers

    monkeypatch.setattr(document_readers, "_BINARY_SNIFF_BYTES", 1024)
    return 1024


class TestReaderJudgesTheWholeFile:
    """The head of a file is not the file: the UTF-16 signature is a property
    of all of it, and so is what intake accepted."""

    def test_bomless_utf16_with_a_cjk_heavy_first_megabyte_is_read(self, tmp_path):
        # 6.4 MB. The first 1 MB is mostly ideographs (17% NUL bytes), the
        # whole file is 44% NUL: UTF-16 by the rule the reader always used.
        text = "東東東東,a\n" * 100_000 + "Category,Amount,1200\n" * 120_000
        data = text.encode("utf-16-le")
        assert data[:1_000_000].count(0) / 1_000_000 < 0.25
        assert is_valid_file_content(data, "csv") is True
        # bool(): no character diff of 3 million characters if this fails.
        assert bool(_read(tmp_path, data) == text)

    def test_the_same_shape_at_a_small_sample_size(self, tmp_path, small_sniff):
        text = "東東東東,a\n" * 200 + "Category,Amount,1200\n" * 240
        data = text.encode("utf-16-le")
        assert data[:small_sniff].count(0) / small_sniff < 0.25
        assert is_valid_file_content(data, "csv") is True
        assert _read(tmp_path, data) == text

    def test_a_file_shorter_than_the_head_sample_is_decoded_once(self, tmp_path, monkeypatch):
        from app.services import document_readers

        seen = []
        real = document_readers.decode_text_bytes

        def spy(raw, *, complete=True):
            seen.append((len(raw), complete))
            return real(raw, complete=complete)

        monkeypatch.setattr(document_readers, "decode_text_bytes", spy)
        assert _read(tmp_path, b"a,b\n1,2\n") == "a,b\n1,2\n"
        assert seen == [(8, True)]

    def test_a_large_binary_is_refused_on_its_head_alone(self, tmp_path, monkeypatch, small_sniff):
        import random

        from app.services import document_readers

        def never(raw, *, complete=True):
            raise AssertionError("the whole file was read and decoded")

        monkeypatch.setattr(document_readers, "decode_text_bytes", never)
        rng = random.Random(3)
        assert _read(tmp_path, bytes(rng.randrange(256) for _ in range(20_000))) is None

    def test_the_head_check_only_refuses_what_the_full_decode_refuses(self, small_sniff):
        """Seeded sweep over text in several encodings, cut and mixed with
        junk: whenever the head sample alone says "not text", so must the
        decode of the whole file."""
        import random

        from app.services.document_readers import _head_rules_out_text, decode_text_bytes

        rng = random.Random(1288)
        alphabet = ["a", "b", ",", "\n", " ", "é", "–", "😀", "東", "上", "я", "\x01", "\x00", "\x81"]
        refused_on_head = 0
        for _ in range(1500):
            weights = [rng.random() ** 3 for _ in alphabet]
            weights[11] *= rng.choice([0, 0.05, 1])
            weights[12] *= rng.choice([0, 0, 0.02])
            weights[13] *= rng.choice([0, 0.05])
            text = "".join(rng.choices(alphabet, weights, k=rng.randrange(0, 3 * small_sniff)))
            kind = rng.choice(["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252", "random", "mixed"])
            if kind == "random":
                data = bytes(rng.randrange(256) for _ in range(len(text)))
            elif kind == "mixed":
                data = text.encode("utf-8") + bytes(rng.randrange(1, 256) for _ in range(rng.randrange(0, 2000)))
            else:
                data = text.encode(kind, errors="ignore")
            if rng.random() < 0.15:
                data = data[: rng.randrange(0, len(data) + 1)]
            if len(data) >= small_sniff and _head_rules_out_text(data[:small_sniff]):
                refused_on_head += 1
                assert decode_text_bytes(data) is None, (kind, data[:40])
        assert refused_on_head > 100  # the sweep does reach the head check

    def test_a_nul_late_in_a_large_utf8_file_does_not_turn_it_into_cp1252(self, tmp_path, small_sniff):
        # The byte-level test passes this file, so it has always been read on
        # its decoded head; judging the tail's characters as well sent it down
        # the ladder to cp1252 ("cafÃ©").
        text = "café,1\n" * 600 + "\x00" + "café,1\n" * 10
        data = text.encode("utf-8")
        assert is_valid_file_content(data, "csv") is True
        assert _read(tmp_path, data) == text


class TestUtf16ByteOrderMarkMustBeBorneOut:
    """FF FE / FE FF are also "ÿþ" / "þÿ" in cp1252."""

    def test_cp1252_text_that_starts_with_y_diaeresis_thorn_is_not_utf16(self, tmp_path):
        text = "ÿþ is thorn, café\n" * 20
        data = text.encode("cp1252")
        assert data.startswith(b"\xff\xfe") and len(data) % 2 == 0
        assert is_valid_file_content(data, "txt") is True
        assert _read(tmp_path, data, "txt") == text

    @pytest.mark.parametrize("mark", [b"\xff\xfe", b"\xfe\xff"])
    def test_one_byte_text_behind_the_two_bytes_is_not_utf16(self, tmp_path, mark):
        body = b"plain ascii text line\n" * 50
        assert is_valid_file_content(mark + body, "txt") is True
        assert _read(tmp_path, mark + body, "txt") == (mark + body).decode("cp1252")

    @pytest.mark.parametrize("order", ["utf-16-le", "utf-16-be"])
    def test_mostly_non_latin_utf16_behind_a_real_mark_is_still_utf16(self, tmp_path, order):
        # Few NUL bytes: only the line breaks and tabs have a zero high byte.
        text = "名前\t金額\n" + "東京都\t千\n" * 100
        mark = b"\xff\xfe" if order == "utf-16-le" else b"\xfe\xff"
        data = mark + text.encode(order)
        assert data.count(0) / len(data) < 0.25
        assert is_valid_file_content(data, "csv") is True
        assert _read(tmp_path, data) == text

    @pytest.mark.parametrize("order", ["utf-16-le", "utf-16-be"])
    def test_ideographs_alone_behind_a_mark_are_utf16(self, tmp_path, order):
        # No line break, no ASCII, no NUL byte at all: the decode reads as
        # text, so the mark is believed.
        mark = b"\xff\xfe" if order == "utf-16-le" else b"\xfe\xff"
        data = mark + "東京".encode(order)
        assert 0 not in data
        assert _read(tmp_path, data, "txt") == "東京"

    # A line of non-Latin text saved as "Unicode": no character below U+0100,
    # so no zero high byte, and a 20/09/0A/0D byte inside most characters
    # (“ is U+201C, Р is U+0420, 名 is U+540D, all of Devanagari is U+09xx).
    NO_ASCII_AT_ALL = {
        "chinese-with-curly-quotes": "他说“你好”，然后离开了。" * 25,
        "russian-600-bytes": "Россия" * 50,
        "russian-one-word": "Россия",
        "japanese-names": "名前都市田中太郎東京",
        "hindi": "नमस्ते" * 60,
        "chinese-one-line-over-256-bytes": "研究管理部门负责审查每一份提案，然后提交给资助机构。预算必须经过系主任批准。" * 4,
        "chinese-one-line-under-256-bytes": "研究管理部门负责审查每一份提案，然后提交给资助机构。",
        "persian-with-zero-width-non-joiners": "دفترپژوهش‌هاهرپیشنهادراپیشازارسالبررسیمی‌کند",
        "emoji": "😀🎉🚀🚀🚀👍🏽🇺🇸🧑‍🚀",
        "box-drawing": "┌──┬──┐│東│京│└──┴──┘",
    }

    @pytest.mark.parametrize("name", sorted(NO_ASCII_AT_ALL))
    @pytest.mark.parametrize("order", ["utf-16-le", "utf-16-be"])
    def test_text_with_no_ascii_behind_a_mark_is_utf16(self, tmp_path, name, order):
        text = self.NO_ASCII_AT_ALL[name]
        mark = b"\xff\xfe" if order == "utf-16-le" else b"\xfe\xff"
        data = mark + text.encode(order)
        if "over-256" in name:
            assert len(data) >= 256
        if "under-256" in name:
            assert len(data) < 256
        assert is_valid_file_content(data, "txt") is True
        assert _read(tmp_path, data, "txt") == text

    # cp1252 that happens to begin "ÿþ" / "þÿ": its UTF-16 reading is full of
    # format characters, unassigned code points and CJK Extension A.
    ONE_BYTE_BEHIND_THE_MARK = {
        "one-line": "ÿþ is thorn, café\n",
        "two-lines": "ÿþ is thorn\nline two\n",
        "be-mark": "þÿ hi there\n",
        "640-kb": "ÿþ smart “quotes” – naïve café\r\n" * 20000,
        "english-prose": "ÿþ" + "The budget must be approved by the department chair before it is sent. " * 3,
        "french-prose": "þÿ" + "L'été dernier, le budget a été approuvé par le directeur du département. " * 3,
        "german-prose": "ÿþ" + "Für die Größe des Budgets ist der Lehrstuhl zuständig; Änderungen sind möglich. " * 3,
        "spanish-prose": "þÿ" + "El año pasado, el presupuesto fue aprobado por la directora. ¿Dónde está? " * 3,
        "csv-rows": "ÿþName,City,Amount\r\nJosé,Zürich,1200\r\nRenée,Málaga,300\r\n",
        "csv-rows-odd-length": "ÿþName,City,Amount\r\nJosé,Zürich,1200\r\nRenée,Málaga,30\r\n",
        "capitals": "ÿþNOTICE OF AWARD\nPRINCIPAL INVESTIGATOR: DR. SMITH\nTOTAL: $1,250,000\n",
        "json": 'ÿþ{"name":"José","amount":1200,"tags":["a","b"],"ok":true}',
        "dates": "þÿ2024-01-15\n2024-02-01\n2024-03-31\n2025-12-01\n",
    }

    @pytest.mark.parametrize("name", sorted(ONE_BYTE_BEHIND_THE_MARK))
    def test_cp1252_behind_the_mark_still_reads_as_cp1252(self, tmp_path, name):
        text = self.ONE_BYTE_BEHIND_THE_MARK[name]
        data = text.encode("cp1252")
        assert data[:2] in (b"\xff\xfe", b"\xfe\xff")
        assert is_valid_file_content(data, "txt") is True
        # bool(): no character diff of the 640 KB case if this fails.
        assert bool(_read(tmp_path, data, "txt") == text)

    def test_the_plausibility_test_on_its_own(self):
        from app.services.document_readers import _utf16_reading_is_implausible

        for text in self.NO_ASCII_AT_ALL.values():
            assert _utf16_reading_is_implausible(text) is False
        assert _utf16_reading_is_implausible("") is False
        # One private-use bullet or rare ideograph in a paragraph is allowed.
        assert _utf16_reading_is_implausible("研究管理部门负责审查" * 10 + "\uf0b7㐀") is False
        for text in self.ONE_BYTE_BEHIND_THE_MARK.values():
            body = text.encode("cp1252")[2:]
            body = body[: len(body) - len(body) % 2]
            for order in ("utf-16-le", "utf-16-be"):
                try:
                    misread = body.decode(order)
                except UnicodeDecodeError:
                    continue  # an unpaired surrogate: not UTF-16 at all
                assert _utf16_reading_is_implausible(misread) is True, (text[:20], order)

    @pytest.mark.parametrize("mark", [b"\xff\xfe", b"\xfe\xff"])
    def test_random_bytes_behind_a_mark_are_not_admitted_by_the_tie_break(self, mark):
        """Random 16-bit units are mostly assigned CJK and Hangul, so the
        plausibility test is not a binary filter; the surrogate, NUL and
        density gates in front of it are."""
        import random

        from app.services.document_readers import decode_text_bytes

        rng = random.Random(1288)
        for size in (256, 512, 1024, 9000):
            accepted = sum(
                decode_text_bytes(mark + bytes(rng.randrange(256) for _ in range(size))) is not None
                for _ in range(300)
            )
            assert accepted <= (6 if size == 256 else 0), size

    @pytest.mark.parametrize("order", ["utf-16-le", "utf-16-be"])
    def test_latin_text_behind_a_mark(self, tmp_path, order):
        text = "Category\tAmount\r\n" + "Café – Salaries\t1,200\r\n" * 60
        mark = b"\xff\xfe" if order == "utf-16-le" else b"\xfe\xff"
        data = mark + text.encode(order)
        assert is_valid_file_content(data, "csv") is True
        assert _read(tmp_path, data) == text

    @pytest.mark.parametrize("mark", [b"\xff\xfe", b"\xfe\xff"])
    def test_a_bare_mark_is_an_empty_file(self, tmp_path, mark):
        assert is_valid_file_content(mark, "csv") is True
        assert _read(tmp_path, mark) == ""


class TestBigEndianUtf16WithoutByteOrderMark:
    TEXT = "Category\tAmount\n" + "Salaries\t1,200\n" * 60

    def test_is_read_in_its_own_byte_order(self, tmp_path):
        data = self.TEXT.encode("utf-16-be")
        assert is_valid_file_content(data, "csv") is True
        # Python's utf-16 codec assumes little-endian here: "䌀愀琀攀…".
        assert _read(tmp_path, data) == self.TEXT

    def test_little_endian_is_unchanged(self, tmp_path):
        assert _read(tmp_path, self.TEXT.encode("utf-16-le")) == self.TEXT

    @pytest.mark.parametrize("text", ["😀", "😀😀😀a", "ĀĀa"])
    def test_nuls_that_are_not_ascii_high_bytes_do_not_pick_the_order(self, tmp_path, text):
        # The low half of 😀's surrogate pair is 00 DE and Ā is 00 01: NULs in
        # the first byte of a little-endian unit, as in big-endian ASCII.
        data = text.encode("utf-16-le")
        assert is_valid_file_content(data, "txt") is True
        assert _read(tmp_path, data, "txt") == text

    def test_big_endian_with_a_cjk_heavy_start_is_read(self, tmp_path, small_sniff):
        text = "東東東東,a\n" * 200 + "Category,Amount,1200\n" * 240
        assert _read(tmp_path, text.encode("utf-16-be")) == text

    def test_a_sample_of_a_longer_big_endian_file_is_accepted(self, monkeypatch):
        from app.utils import file_validation

        monkeypatch.setattr(file_validation, "TEXT_SAMPLE_BYTES", 1024)
        text = "Category\tAmount\n" + "😀\t1\n" * 2000
        assert is_valid_file_content(text.encode("utf-16-be"), "csv") is True

    def test_surrogate_pairs_survive(self, tmp_path):
        text = "name\tmood\n" + "row\t😀\n" * 200
        assert _read(tmp_path, text.encode("utf-16-be")) == text


def _zip_bytes(method: int, payload: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as zf:
        zf.writestr("a.txt", payload)
    return buf.getvalue()


def _pseudo_random(seed: int, n: int, low: int = 0) -> bytes:
    import random

    rng = random.Random(seed)
    return bytes(rng.randrange(low, 256) for _ in range(n))


_LATIN = "Category\tAmount\r\n" + "Café – Salaries\t1,200\r\n" * 60
_CJK = "名前\t金額\n" + "東京都\t千\n" * 100

# Not text under any name: refused at intake and by the reader.
_NOT_TEXT = {
    "zip-deflated": _zip_bytes(zipfile.ZIP_DEFLATED, _pseudo_random(1, 5000)),
    "zip-stored": _zip_bytes(zipfile.ZIP_STORED, b"hello world\n" * 500),
    "png": b"\x89PNG\r\n\x1a\n" + _pseudo_random(2, 5000),
    "elf": b"\x7fELF\x02\x01\x01\x00" + _pseudo_random(3, 5000),
    "mz-exe": b"MZ\x90\x00\x03\x00\x00\x00" + _pseudo_random(4, 5000),
    "gzip": __import__("gzip").compress(_pseudo_random(5, 4000)),
    "zlib": __import__("zlib").compress(b"hello world" * 1000),
    "random-20k": _pseudo_random(6, 20_000),
    "utf-32-le-bom": _LATIN.encode("utf-32"),
    "utf-32-be-bom": b"\x00\x00\xfe\xff" + _LATIN.encode("utf-32-be"),
    "utf-16-lone-surrogate": (
        b"\xff\xfe" + "abc".encode("utf-16-le") * 50 + b"\x3d\xd8" + "abc".encode("utf-16-le") * 50
    ),
    "utf-8-with-nul": b"a,b\n1,\x002\n" * 50,
    "utf-8-ending-in-nul": b"a,b\n1,2\n\x00",
    "six-percent-control-characters": b"abcdefghijklmnop\x01" * 100,
    "random-behind-a-utf16-mark": b"\xff\xfe" + _pseudo_random(7, 20_000, low=1),
    "control-characters-behind-a-utf16-mark": b"\xff\xfe" + b"\x01\x00\x02\x00\x03\x00\x04\x00te" * 200,
}

# Text, or at least bytes the reader has always read: whatever intake says,
# the reader must say the same.
_AGREEMENT_CASES = {
    "empty": b"",
    "utf-8": _LATIN.encode("utf-8"),
    "utf-8-bom": b"\xef\xbb\xbf" + _LATIN.encode("utf-8"),
    "utf-8-bom-only": b"\xef\xbb\xbf",
    "utf-8-partial-bom": b"\xef\xbb",
    "utf-8-japanese": _CJK.encode("utf-8"),
    "utf-8-emoji": ("😀 hello, wörld\n" * 50).encode("utf-8"),
    "utf-8-char-cut-at-the-head-sample": b"a" * 1023 + "–".encode("utf-8") * 2000,
    "utf-8-4-byte-char-cut-at-the-head-sample": b"a" * 1022 + "😀".encode("utf-8") * 900,
    "utf-8-truncated-last-char": ("x" * 300 + "–").encode("utf-8")[:-1],
    "utf-8-nul-in-the-tail": ("café,1\n" * 600 + "\x00" + "café,1\n" * 10).encode("utf-8"),
    "utf-16-bom": _LATIN.encode("utf-16"),
    "utf-16-be-bom": b"\xfe\xff" + _LATIN.encode("utf-16-be"),
    "utf-16-bom-cjk": _CJK.encode("utf-16"),
    "utf-16-bom-russian-no-ascii": ("Россия" * 50).encode("utf-16"),
    "utf-16-bom-chinese-no-ascii": ("他说“你好”，然后离开了。" * 25).encode("utf-16"),
    "utf-16-be-bom-hindi-no-ascii": b"\xfe\xff" + ("नमस्ते" * 60).encode("utf-16-be"),
    "utf-16-bom-japanese-short": "名前都市田中太郎東京".encode("utf-16"),
    "utf-16-le-no-bom-emoji": "😀😀😀a".encode("utf-16-le"),
    "letters-behind-a-utf16-mark": b"\xff\xfeabcd",
    "control-pattern-behind-a-utf16-mark": b"\xfe\xff" + b"\x01\x02\x03\x04 text " * 200,
    "utf-16-bom-only-le": b"\xff\xfe",
    "utf-16-bom-only-be": b"\xfe\xff",
    "utf-16-bom-odd-length": _LATIN.encode("utf-16") + b"\n",
    "utf-16-bom-pair-cut-at-the-head-sample": ("a" * 510 + "😀" * 700 + "\n").encode("utf-16"),
    "utf-16-le-no-bom": _LATIN.encode("utf-16-le"),
    "utf-16-be-no-bom": _LATIN.encode("utf-16-be"),
    "utf-16-le-no-bom-cjk-head": (
        "東東東東,a\n" * 200 + "Category,Amount,1200\n" * 240
    ).encode("utf-16-le"),
    "utf-16-le-no-bom-cjk-only": _CJK.encode("utf-16-le"),
    "utf-16-le-no-bom-pair-cut-at-the-head-sample": ("a" * 511 + "😀" * 700 + "\n").encode("utf-16-le"),
    "cp1252": _LATIN.encode("cp1252"),
    "cp1252-starting-with-a-utf16-mark": ("ÿþ is thorn, café\n" * 20).encode("cp1252"),
    "ascii-behind-a-utf16-mark": b"\xff\xfe" + b"plain ascii text line\n" * 50,
    "ascii-behind-a-utf16-mark-odd-length": b"\xff\xfe" + b"plain ascii text line\n" * 50 + b"x",
    "cp1252-behind-a-be-mark": b"\xfe\xff" + _LATIN.encode("cp1252"),
    "cp1251": ("Отдел управления научными исследованиями\n" * 20).encode("cp1251"),
    "one-byte-ff": b"\xff",
    "dos-text-with-eof-marker": b"hello world\r\n\x1a",
    "text-then-binary-tail": b"a,b,c,d\n" * 400 + _pseudo_random(8, 1100),
    "text-binary-text": b"a,b,c,d\n" * 300 + _pseudo_random(9, 1100) + b"a,b,c,d\n" * 300,
    "cjk-utf-8-then-binary-tail": _CJK.encode("utf-8") * 2 + _pseudo_random(10, 1100),
    **_NOT_TEXT,
}


class TestStillRefused:
    """Nothing that was refused as binary got in with the wider encodings."""

    @pytest.mark.parametrize("name", sorted(_NOT_TEXT))
    @pytest.mark.parametrize("ext", ["csv", "txt", "md"])
    def test_intake_refuses(self, name, ext):
        assert is_valid_file_content(_NOT_TEXT[name], ext) is False

    @pytest.mark.parametrize("name", sorted(_NOT_TEXT))
    def test_the_reader_refuses(self, name, tmp_path):
        assert _read(tmp_path, _NOT_TEXT[name]) is None


class TestIntakeAndReaderAgree:
    """A file intake accepts is a file the reader reads: both are
    ``decode_text_bytes`` of the file's bytes (up to the 8 MB intake sample).
    Storing a document that then fails extraction is the failure to avoid."""

    @pytest.mark.parametrize("name", sorted(_AGREEMENT_CASES))
    @pytest.mark.parametrize("sniff", [None, 1024, 300])
    def test_intake_accepts_means_the_reader_returns_text(self, name, sniff, tmp_path, monkeypatch):
        from app.services import document_readers

        if sniff:
            # Small samples put these inputs across the reader's head and
            # tail boundaries, where the two used to part ways.
            monkeypatch.setattr(document_readers, "_BINARY_SNIFF_BYTES", sniff)
        data = _AGREEMENT_CASES[name]
        accepted = is_valid_file_content(data, "csv")
        text = _read(tmp_path, data)
        if accepted:
            assert text is not None
        assert text == document_readers.decode_text_bytes(data)
        assert accepted is (text is not None)

    def test_the_cases_cover_both_verdicts(self):
        verdicts = {is_valid_file_content(data, "csv") for data in _AGREEMENT_CASES.values()}
        assert verdicts == {True, False}


class TestUploadRefusesUnreadableText:
    """``upload_document`` tells the person what to do with a text file it
    can't read, and keeps the generic message for every other format."""

    @staticmethod
    async def _upload(tmp_path, data: bytes, filename: str, *, as_bytes: bool = False):
        import base64
        from unittest.mock import AsyncMock, MagicMock, patch

        from app.config import Settings
        from app.services import file_service

        user = MagicMock(user_id="u1", is_admin=False)
        settings = Settings(max_upload_size_mb=5, upload_dir=str(tmp_path / "uploads"),
                            jwt_secret_key="t", environment="development")
        extension = filename.rsplit(".", 1)[1]
        storage = MagicMock(write=AsyncMock())
        with patch("app.services.file_service.SmartDocument") as MockDoc, \
             patch("app.services.storage.get_storage", return_value=storage):
            MockDoc.find_one = AsyncMock(return_value=None)
            try:
                if as_bytes:
                    await file_service.upload_document_bytes(
                        data=data, filename=filename, raw_extension=extension,
                        user=user, settings=settings,
                    )
                else:
                    await file_service.upload_document(
                        blob=base64.b64encode(data).decode(), filename=filename,
                        raw_extension=extension, user=user, settings=settings,
                    )
            finally:
                # Refused before anything is stored.
                storage.write.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_binary_named_csv_gets_the_csv_message(self, tmp_path):
        with pytest.raises(ValueError) as exc:
            await self._upload(tmp_path, _NOT_TEXT["random-20k"], "export.csv")
        assert str(exc.value) == (
            "This CSV doesn't contain text Vandalizer can read. "
            "Save it as CSV UTF-8 and upload again."
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("filename", ["notes.txt", "README.MD"])
    async def test_other_text_files_get_their_own_message(self, tmp_path, filename):
        ext = filename.rsplit(".", 1)[1].lower()
        with pytest.raises(ValueError) as exc:
            await self._upload(tmp_path, _NOT_TEXT["utf-32-le-bom"], filename)
        assert str(exc.value) == (
            f"This .{ext} file doesn't contain text Vandalizer can read. "
            "Save it as UTF-8 text and upload again."
        )

    @pytest.mark.asyncio
    async def test_other_formats_keep_the_extension_message(self, tmp_path):
        with pytest.raises(ValueError, match="File content does not match its extension"):
            await self._upload(tmp_path, b"a,b\n1,2\n", "report.pdf")

    @pytest.mark.asyncio
    async def test_an_upload_already_in_bytes_gets_the_same_message(self, tmp_path):
        from app.services import file_service

        if not hasattr(file_service, "upload_document_bytes"):
            pytest.skip("this branch has no bytes upload path (management API)")
        with pytest.raises(ValueError, match="This CSV doesn't contain text Vandalizer can read"):
            await self._upload(tmp_path, _NOT_TEXT["png"], "export.csv", as_bytes=True)
