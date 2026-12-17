"""In-browser preview. PDFs and audio are shown by the browser through a short-lived link;
Word, PowerPoint and spreadsheets are turned into a simple readable rendering (not a pixel-perfect copy)."""
import io

from .config import get_settings
from .models import File
from .rows import parse_sheets
from .storage import get_storage

AUDIO = {"mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4"}
MAX_BLOCKS, MAX_SLIDES, MAX_ROWS, MAX_SHEETS, MAX_COLS = 400, 80, 100, 8, 40


def _word(data: bytes) -> dict:
    from docx import Document
    from docx.table import Table
    blocks, more = [], False
    for item in Document(io.BytesIO(data)).iter_inner_content():
        if len(blocks) >= MAX_BLOCKS:
            more = True
            break
        if isinstance(item, Table):
            rows = [[c.text.strip()[:300] for c in r.cells[:MAX_COLS]] for r in item.rows[:MAX_ROWS]]
            if rows:
                blocks.append({"t": "table", "rows": rows})
            continue
        text = item.text.strip()
        if not text:
            continue
        style = (item.style.name if item.style is not None else "") or ""
        if style.startswith("Heading") or style == "Title":
            level = 1 if style == "Title" else min(int(style[-1]) if style[-1].isdigit() else 2, 3)
            blocks.append({"t": "h", "level": level, "text": text[:500]})
        elif style.startswith("List"):
            blocks.append({"t": "li", "text": text[:2000]})
        else:
            blocks.append({"t": "p", "text": text[:4000]})
    return {"kind": "document", "blocks": blocks, "more": more}


def _slides(data: bytes) -> dict:
    from pptx import Presentation
    slides = []
    deck = Presentation(io.BytesIO(data)).slides
    for n, slide in enumerate(deck, start=1):
        if n > MAX_SLIDES:
            break
        title_shape = slide.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
        lines = []
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            if shape.has_text_frame:
                lines += [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
            elif getattr(shape, "has_table", False) and shape.has_table:
                lines += [" · ".join(c.text.strip() for c in r.cells) for r in shape.table.rows]
        slides.append({"n": n, "title": title[:300], "lines": [l[:1000] for l in lines[:40]]})
    return {"kind": "slides", "slides": slides, "more": len(deck) > MAX_SLIDES, "total": len(deck)}


def _table(name: str, data: bytes) -> dict:
    sheets = parse_sheets(name, data)
    return {"kind": "table", "more_sheets": len(sheets) > MAX_SHEETS, "sheets": [
        {"name": s.name, "headers": s.headers[:MAX_COLS], "total_rows": len(s.rows),
         "rows": [[c[:200] for c in cells[:MAX_COLS]] for _, cells in s.rows[:MAX_ROWS]]}
        for s in sheets[:MAX_SHEETS]]}


def build(f: File) -> dict:
    ext = f.name.rsplit(".", 1)[-1].lower()
    storage = get_storage()
    if f.file_type == "pdf":
        # The content type is fixed by us, never taken from the upload.
        return {"kind": "pdf", "url": storage.signed_url(f.storage_key, f.name, "application/pdf", inline=True)}
    if f.file_type == "audio":
        return {"kind": "audio", "url": storage.signed_url(f.storage_key, f.name, AUDIO.get(ext, "audio/mpeg"),
                                                           inline=True)}
    if f.size_bytes > get_settings().extract_max_mb * 1024 * 1024:
        return {"kind": "none", "reason": "This file is too large to preview. Download it instead."}
    try:
        with storage.open(f.storage_key) as src:
            data = src.read()
        if f.file_type == "word":
            return _word(data)
        if f.file_type == "presentation":
            return _slides(data)
        if f.file_type == "spreadsheet":
            return _table(f.name, data)
    except FileNotFoundError:
        return {"kind": "none", "reason": "The stored file is missing (temporary storage was cleared)."}
    except Exception:
        return {"kind": "none", "reason": "This file could not be opened for preview. Download it instead."}
    return {"kind": "none", "reason": "No preview for this kind of file."}
