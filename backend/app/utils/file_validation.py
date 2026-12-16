import io
import zipfile

ALLOWED_EXTS = {"pdf", "doc", "docx", "xlsx", "xls", "csv", "txt", "md"}
# Plain-text formats: there are no magic bytes to check, only whether the
# bytes decode to text.
TEXT_EXTS = frozenset({"csv", "txt", "md"})
# How much of a text upload the intake check decodes. Even, so a UTF-16
# sample ends on a code-unit boundary.
TEXT_SAMPLE_BYTES = 8 * 1024 * 1024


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
