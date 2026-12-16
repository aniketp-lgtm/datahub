"""Text extraction for search. Audio transcription is not part of phase 1."""
import csv
import io
from typing import BinaryIO

MAX_CHARS = 400_000  # keeps the search index within PostgreSQL's limits

EXTENSIONS = {
    "xlsx": "spreadsheet", "xlsm": "spreadsheet", "csv": "spreadsheet",
    "pptx": "presentation", "pdf": "pdf", "docx": "word",
    "mp3": "audio", "wav": "audio", "m4a": "audio",
}


def file_type_for(filename: str) -> str | None:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return EXTENSIONS.get(ext)


def extract_text(filename: str, file_type: str, src: BinaryIO) -> str | None:
    """Returns the text, or None when this type has no text to extract (audio)."""
    if file_type == "audio":
        return None
    data = io.BytesIO(src.read())
    ext = filename.rsplit(".", 1)[-1].lower()
    if file_type == "pdf":
        from pypdf import PdfReader
        text = "\n".join((page.extract_text() or "") for page in PdfReader(data).pages)
    elif file_type == "word":
        from docx import Document
        d = Document(data)
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" ".join(c.text for c in row.cells))
        text = "\n".join(parts)
    elif file_type == "presentation":
        from pptx import Presentation
        parts = []
        for slide in Presentation(data).slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
        text = "\n".join(parts)
    elif file_type == "spreadsheet" and ext == "csv":
        rows = csv.reader(io.StringIO(data.getvalue().decode("utf-8", errors="replace")))
        text = "\n".join(" ".join(r) for r in rows)
    elif file_type == "spreadsheet":
        from openpyxl import load_workbook
        wb = load_workbook(data, read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(ws.title)
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None]
                if cells:
                    parts.append(" ".join(cells))
        text = "\n".join(parts)
    else:
        return None
    return text.replace("\x00", " ")[:MAX_CHARS]
