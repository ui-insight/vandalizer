import io
import zipfile

ALLOWED_EXTS = {"pdf", "doc", "docx", "xlsx", "xls", "csv", "txt", "md"}
# Plain-text formats: there are no magic bytes to check, only whether the
# bytes decode to text.
TEXT_EXTS = frozenset({"csv", "txt", "md"})


def unreadable_text_message(extension: str) -> str:
    """What to tell someone whose text file is in an encoding we can't read."""
    ext = extension.lower().lstrip(".")
    if ext == "csv":
        return (
            "This CSV isn't in a text encoding Vandalizer can read. "
            "Save it as CSV UTF-8 and upload again."
        )
    return (
        f"This .{ext} file isn't in a text encoding Vandalizer can read. "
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
        # The reader's own rule, on the whole file: UTF-8, UTF-16 (Tableau
        # exports) and cp1252 (Excel on Windows) are all read downstream, and
        # a strict UTF-8 decode of a fixed-size slice also refused valid UTF-8
        # whenever a multi-byte character straddled the slice end (#1288).
        from app.services.document_readers import decode_text_bytes

        return decode_text_bytes(data) is not None

    return False
