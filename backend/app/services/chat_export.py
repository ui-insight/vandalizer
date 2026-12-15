"""Deterministic exports. No model calls, external fetches, storage or publication."""
from docx.text.paragraph import Paragraph
from openpyxl.worksheet.worksheet import Worksheet
from app.schemas.chat_export import ExportMessage


import io
import re
from html import escape

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PageElement
from docx import Document
from docx.shared import Inches, Pt
from markdown_it import MarkdownIt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.schemas.chat_export import ChatExportRequest

MIME_TYPES = {
    "html": "text/html",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _readable_math(text: str) -> str:
    """Convert the small LaTeX subset used in chat arithmetic to plain text."""
    text = re.sub(r"\s*\\text\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:times|cdot)\b", "×", text)
    text = re.sub(r"\\(?:le|leq)\b", "≤", text)
    text = re.sub(r"\\(?:ge|geq)\b", "≥", text)
    text = re.sub(r"\\div\b", "÷", text)
    return text.replace(r"\%", "%").replace(r"\$", "$").replace("$$", "")


def _message_html(message: ExportMessage) -> str:
    # Raw HTML is displayed as text. Images never cause external requests.
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    md.add_render_rule("image", lambda renderer, tokens, idx, options, env: escape(tokens[idx].content))
    body = md.render(_readable_math(message.content))
    tools = "".join(f'<p class="tool">{escape(t)}</p>' for t in message.tools)
    evidence = f'<div class="evidence">{md.render(_readable_math(message.evidence))}</div>' if message.evidence else ""
    return f'<section><h2>{message.role.title()}</h2>{body}{tools}{evidence}</section>'


def _inline(paragraph: Paragraph, node: PageElement, bold: bool=False, italic: bool=False) -> None:
    if isinstance(node, NavigableString):
        run = paragraph.add_run(str(node))
        run.bold, run.italic = bold, italic
        return
    if not isinstance(node, Tag):
        return
    if node.name == "br":
        paragraph.add_run().add_break()
        return
    for child in node.children:
        _inline(paragraph, child, bold or node.name in ("strong", "b"), italic or node.name in ("em", "i"))
    if node.name == "a" and node.get("href"):
        # Keep the actual destination readable even when printed.
        paragraph.add_run(f' ({node["href"]})')


def _docx(soup: BeautifulSoup) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = section.bottom_margin = Inches(0.7)
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading("Chat export", 0)

    def blocks(parent: Tag) -> None:
        for node in parent.children:
            if not isinstance(node, Tag):
                continue
            if node.name == "table":
                rows = node.select("tr")
                cols = max(len(row.find_all(["th", "td"], recursive=False)) for row in rows)
                table = doc.add_table(rows=0, cols=cols)
                table.style = "Light Shading Accent 1"
                for row in rows:
                    cells = table.add_row().cells
                    for cell, source in zip(cells, row.find_all(["th", "td"], recursive=False)):
                        _inline(cell.paragraphs[0], source, bold=source.name == "th")
            elif node.name in ("section", "ul", "ol", "blockquote"):
                blocks(node)
            elif node.name == "li":
                p = doc.add_paragraph(style="List Number" if node.parent is not None and node.parent.name == "ol" else "List Bullet")
                for child in node.children:
                    if isinstance(child, Tag) and child.name in ("ul", "ol"):
                        blocks(child)
                    else:
                        _inline(p, child)
            elif node.name == "pre":
                p = doc.add_paragraph(node.get_text())
                for run in p.runs:
                    run.font.name = "Consolas"
                    run.font.size = Pt(9)
            elif node.name == "hr":
                doc.add_paragraph("—")
            else:
                level = int(node.name[1]) if re.fullmatch(r"h[1-6]", node.name) else 0
                p = doc.add_heading(level=level) if level else doc.add_paragraph()
                _inline(p, node)

    blocks(soup)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


_NUMBER = re.compile(r"(-)?(\$)?((?:0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)(?:\.(\d+))?)(%)?")


def _cell(sheet: Worksheet, row: int, column: int, value: str, numeric: bool=False) -> None:
    # Force strings to literal cells: formulas and Excel error tokens remain text.
    cell = sheet.cell(row, column)
    cell.value = value
    cell.data_type = "s"
    match = _NUMBER.fullmatch(value.strip()) if numeric else None
    # Leading-zero identifiers and >15 digits stay text; Excel would corrupt them.
    if match and not (match[2] and match[5]) and len(re.sub(r"\D", "", value)) <= 15:
        sign, dollar, digits, decimals, percent = match.groups()
        number = float(digits.replace(",", "")) * (-1 if sign else 1)
        places = "." + "0" * len(decimals) if decimals else ""
        if percent:
            cell.value, cell.number_format = number / 100, f"0{places}%"
        else:
            cell.value = number if decimals else int(number)
            if dollar:
                cell.number_format = f'"$"#,##0{places}'
            elif "," in digits:
                cell.number_format = f"#,##0{places}"
        cell.data_type = "n"
    cell.alignment = Alignment(vertical="top", wrap_text=True)


def _cell_text(cell: Tag) -> str:
    return "".join("\n" if isinstance(node, Tag) else str(node) for node in cell.descendants
                   if isinstance(node, NavigableString) or (isinstance(node, Tag) and node.name == "br"))


def _xlsx(body: ChatExportRequest, soup: BeautifulSoup) -> bytes:
    wb = Workbook()
    # Tables come first and the workbook opens on the first one: a user who
    # downloads "the table" should see it, not a transcript of raw markdown.
    for index, table in enumerate(soup.select("table"), 1):
        sheet = wb.create_sheet(f"Table {index}", index - 1)
        section = table.find_parent("section")
        if section is None:
            raise ValueError("Export table must belong to a message")
        message_index = len(list(section.find_previous_siblings("section"))) + 1
        rows = table.select("tr")
        for row_index, row in enumerate(rows, 1):
            for col, source in enumerate(row.find_all(["th", "td"], recursive=False), 1):
                value = _cell_text(source)
                if len(value) > 30000:
                    raise ValueError("A table cell is too long for Excel. Use HTML or Word for this export.")
                _cell(sheet, row_index, col, value, numeric=source.name == "td")
        note = sheet.cell(len(rows) + 2, 1, f"From message {message_index}; source references are on the Conversation sheet.")
        note.font = Font(italic=True, color="64748B")
    transcript = wb.worksheets[-1]
    transcript.title = "Conversation"
    transcript.append(["Message", "Role", "Part", "Content", "Tool summaries", "Source references and warnings"])
    for index, message in enumerate(body.messages, 1):
        values = [message.content, "\n\n".join(message.tools), message.evidence]
        # Excel silently truncates long cells; split them explicitly and retain order.
        chunks = [[v[i:i + 30000] for i in range(0, len(v), 30000)] or [""] for v in values]
        for part in range(max(map(len, chunks))):
            row = transcript.max_row + 1
            transcript.append([index, message.role.title(), part + 1])
            for col, pieces in enumerate(chunks, 4):
                _cell(transcript, row, col, pieces[part] if part < len(pieces) else "")
    for sheet in wb:
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="334155")
        for column in sheet.columns:
            if sheet == transcript:
                width = 42
            else:
                # Size to the longest line, skipping the provenance note.
                lines = [line for c in column if isinstance(c.value, str) and not c.font.italic for line in c.value.split("\n")]
                lines += [str(c.value) for c in column if isinstance(c.value, (int, float))]
                width = min(60, max([10, *(len(line) + 2 for line in lines)]))
            sheet.column_dimensions[column[0].column_letter].width = width
        sheet.freeze_panes = "A2"
    wb.active = 0
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)


def _table_line_breaks(soup: BeautifulSoup) -> None:
    """Models write <br> for a line break inside a markdown table cell; the
    renderer escapes raw HTML, so restore only that tag, only in cells."""
    for cell in soup.select("td, th"):
        for text in list(cell.find_all(string=_BR)):
            if text.find_parent("code"):
                continue
            parts = _BR.split(str(text))
            for i, part in enumerate(parts):
                if i:
                    text.insert_before(soup.new_tag("br"))
                text.insert_before(NavigableString(part))
            text.extract()


def render_chat_export(body: ChatExportRequest, *, title: str = 'Chat export') -> bytes:
    content = "".join(_message_html(m) for m in body.messages)
    soup = BeautifulSoup(content, "html.parser")
    _table_line_breaks(soup)
    tables = soup.select("table")
    if len(tables) > 100 or len(soup.select("td, th")) > 20000:
        raise ValueError("Export has too many table cells. Export fewer messages.")
    if any(len(row.find_all(["th", "td"], recursive=False)) > 100 for row in soup.select("tr")):
        raise ValueError("Export tables support at most 100 columns.")
    if body.format == "docx":
        return _docx(soup)
    if body.format == "xlsx":
        return _xlsx(body, soup)
    page = f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(title)}</title><style>
body{{font:16px/1.6 system-ui,sans-serif;color:#1e293b;max-width:900px;margin:auto;padding:24px}}
section{{border-top:1px solid #cbd5e1;padding:12px 0;overflow-wrap:anywhere}}
table{{display:block;overflow-x:auto;border-collapse:collapse;max-width:100%}}
th,td{{border:1px solid #cbd5e1;padding:8px;text-align:left}}th{{background:#f1f5f9}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f8fafc;padding:12px}}
.evidence,.tool{{font-size:13px;color:#475569;white-space:pre-wrap}}h1,h2,h3{{line-height:1.3}}
@media print{{body{{padding:0}}table{{display:table}}}}
</style></head><body><h1>{escape(title)}</h1>{soup}</body></html>'''
    return page.encode("utf-8")
