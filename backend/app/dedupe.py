"""Duplicate detection. It only records findings for a person to decide on; it never removes anything."""
import hashlib
import json
import re
import uuid

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from .models import DuplicateFinding, File, FileRow
from .rows import Sheet, norm, parse_sheets
from .storage import get_storage

SKETCH_SIZE = 128
MIN_WORDS = 40
SIMILAR_AT = 0.80
MAX_COMPARE = 20
_word = re.compile(r"\w+")


# ---- similar content (documents, slides, PDFs) ----

def text_sketch(text: str | None) -> list[int] | None:
    """The 128 smallest hashes of the text's 4-word sequences. Similar texts share most of them."""
    words = _word.findall((text or "").casefold())
    if len(words) < MIN_WORDS:
        return None
    hashes = set()
    for i in range(len(words) - 3):
        digest = hashlib.blake2b(" ".join(words[i:i + 4]).encode(), digest_size=8).digest()
        hashes.add(int.from_bytes(digest, "big") >> 1)  # fits a signed 64-bit column
    return sorted(hashes)[:SKETCH_SIZE]


def similarity(a: list[int], b: list[int]) -> float:
    sa, sb = set(a), set(b)
    smallest = sorted(sa | sb)[:SKETCH_SIZE]
    if not smallest:
        return 0.0
    return sum(1 for h in smallest if h in sa and h in sb) / len(smallest)


def _live_others(f: File):
    return [File.project_id == f.project_id, File.id != f.id, File.deleted_at.is_(None), File.status == "ready"]


def clear(db: Session, file_id: uuid.UUID) -> None:
    """Forgets earlier results for a file (before re-checking a new version)."""
    db.execute(delete(FileRow).where(FileRow.file_id == file_id))
    db.execute(delete(DuplicateFinding).where(
        DuplicateFinding.status == "open",
        or_(DuplicateFinding.file_id == file_id, DuplicateFinding.other_file_id == file_id)))


def _add(db: Session, f: File, kind: str, other_id, count: int, total: int, detail=None) -> None:
    db.add(DuplicateFinding(project_id=f.project_id, file_id=f.id, other_file_id=other_id, kind=kind,
                            count=count, total=total, detail=json.dumps(detail or [])))


def check_text(db: Session, f: File) -> None:
    f.text_sketch = text_sketch(f.extracted_text)
    if not f.text_sketch:
        return
    others = db.execute(select(File.id, File.text_sketch).where(*_live_others(f), File.text_sketch.is_not(None),
                                                                File.file_type != "spreadsheet")).all()
    for other_id, sketch in others:
        score = similarity(f.text_sketch, sketch)
        if score >= SIMILAR_AT:
            _add(db, f, "similar_content", other_id, round(score * 100), 100)


# ---- spreadsheet rows ----

def _conflicts(mine: list[Sheet], other_file: File, limit: int = 5) -> tuple[int, list[dict]]:
    """Same record, different values. The other spreadsheet is re-read and matched on a column that
    identifies records in BOTH files (filled in and unique in each)."""
    try:
        with get_storage().open(other_file.storage_key) as src:
            theirs = parse_sheets(other_file.name, src.read())
    except Exception:
        return 0, []
    count, examples = 0, []
    for a in mine:
        for b in theirs:
            if a.header_hash != b.header_hash:
                continue
            b_col = {h: i for i, h in enumerate(b.norm_headers)}
            b_unique = {b.norm_headers[i] for i in b.unique_columns()}
            key = next((i for i in a.unique_columns() if a.norm_headers[i] in b_unique), None)
            if key is None:
                continue
            b_key = b_col[a.norm_headers[key]]
            b_rows = {norm(cells[b_key]): (no, cells) for no, cells in b.rows}
            for no, cells in a.rows:
                hit = b_rows.get(norm(cells[key]))
                if hit is None:
                    continue
                diffs = [{"column": a.headers[i], "this": cells[i][:120], "other": hit[1][b_col[h]][:120]}
                         for i, h in enumerate(a.norm_headers) if norm(cells[i]) != norm(hit[1][b_col[h]])]
                if diffs:
                    count += 1
                    if len(examples) < limit:
                        examples.append({"record": f"{a.headers[key]}: {cells[key][:120]}", "sheet": a.name,
                                         "row_this": no, "row_other": hit[0], "differences": diffs[:6]})
    return count, examples


def check_rows(db: Session, f: File, data: bytes) -> None:
    sheets = parse_sheets(f.name, data)
    total = 0
    for s in sheets:
        db.bulk_insert_mappings(FileRow, [
            {"file_id": f.id, "sheet": s.name[:200], "row_no": no, "header_hash": s.header_hash,
             "row_hash": s.row_hash(cells)} for no, cells in s.rows])
        total += len(s.rows)
    if total == 0:
        return
    db.flush()
    mine, theirs = aliased(FileRow), aliased(FileRow)

    # 1. Rows repeated inside this file.
    distinct = db.scalar(select(func.count()).select_from(
        select(FileRow.header_hash, FileRow.row_hash).where(FileRow.file_id == f.id).distinct().subquery()))
    if total - distinct > 0:
        seen, examples = {}, []
        for s in sheets:
            for no, cells in s.rows:
                h = (s.header_hash, s.row_hash(cells))
                if h in seen and len(examples) < 5:
                    examples.append({"sheet": s.name, "row_this": no, "row_first": seen[h],
                                     "values": " · ".join(c for c in cells if c)[:200]})
                seen.setdefault(h, no)
        _add(db, f, "repeated_rows", None, total - distinct, total, examples)

    live = select(File.id).where(*_live_others(f))
    # 2. Rows identical to rows in another spreadsheet of the project (same columns).
    overlaps = db.execute(
        select(theirs.file_id, func.count(func.distinct(mine.row_hash)))
        .join(theirs, (theirs.header_hash == mine.header_hash) & (theirs.row_hash == mine.row_hash))
        .where(mine.file_id == f.id, theirs.file_id.in_(live)).group_by(theirs.file_id)).all()
    for other_id, count in overlaps:
        _add(db, f, "row_overlap", other_id, count, distinct)

    # 3. Same record (same identifier), different values: checked against the most recent
    #    spreadsheets in the project that have the same columns.
    same_shape = db.scalars(
        select(File).where(File.id.in_(live), File.id.in_(
            select(theirs.file_id).where(theirs.header_hash.in_({s.header_hash for s in sheets}))))
        .order_by(File.updated_at.desc()).limit(MAX_COMPARE)).all()
    for other in same_shape:
        count, examples = _conflicts(sheets, other)
        if count:
            _add(db, f, "row_conflict", other.id, count, distinct, examples)


def drop_decided(db: Session, f: File) -> int:
    """After a re-check of a file whose content keeps changing (a linked Google Sheet): a finding a
    person already answered with "keep" is not raised again."""
    def pair(d):
        return d.kind, frozenset((d.file_id, d.other_file_id))

    mine = or_(DuplicateFinding.file_id == f.id, DuplicateFinding.other_file_id == f.id)
    kept = {pair(d) for d in db.scalars(select(DuplicateFinding).where(mine, DuplicateFinding.status == "kept"))}
    dropped = 0
    for d in db.scalars(select(DuplicateFinding).where(DuplicateFinding.file_id == f.id,
                                                       DuplicateFinding.status == "open")):
        if pair(d) in kept:
            db.delete(d)
            dropped += 1
    db.flush()
    return dropped


def check_file(db: Session, f: File, data: bytes | None) -> int:
    """Runs every check that applies to the file. Returns the number of open findings."""
    clear(db, f.id)
    db.flush()
    if f.file_type == "spreadsheet":
        if data is not None:
            check_rows(db, f, data)
    else:
        check_text(db, f)
    db.flush()
    return db.scalar(select(func.count()).select_from(DuplicateFinding).where(
        DuplicateFinding.file_id == f.id, DuplicateFinding.status == "open"))
