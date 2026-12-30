"""What DataHub remembers about a linked sheet beside Google's copy: cell history, earlier versions, and where
comments sit when rows and columns move."""
import gzip
import json
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .models import SheetCellChange, SheetComment, SheetSnapshot, SheetView, now

KEEP_VERSIONS = 20
KEEP_CHANGES = 5000
QUIET = timedelta(minutes=10)          # ordinary editing keeps one version per this long
MAX_CELLS = 200_000                    # larger sheets get no versions, to stay within the server's memory
MAX_BYTES = 3_000_000                  # and the free database is small


def snapshot(db: Session, client, link, user, why: str, *, always: bool = False) -> None:
    """Keeps the sheet as it is now, before it is changed. Costs one read from Google."""
    if not always:
        last = db.scalar(select(SheetSnapshot.at).where(SheetSnapshot.file_id == link.file_id)
                         .order_by(SheetSnapshot.id.desc()).limit(1))
        if last is not None and now() - last < QUIET:
            return
    size = sum(len(t["rows"]) * len(t["rows"][0]) for t in (link.data or {}).get("tabs", []) if t["rows"])
    if size > MAX_CELLS:
        return
    tabs = client.raw()
    data = gzip.compress(json.dumps({k: v["rows"] for k, v in tabs.items()}, separators=(",", ":")).encode())
    if len(data) > MAX_BYTES:
        return
    db.add(SheetSnapshot(file_id=link.file_id, why=why[:100], data=data, user_id=user.id,
                         cells=sum(len(r) for t in tabs.values() for r in t["rows"])))
    db.flush()
    keep = select(SheetSnapshot.id).where(SheetSnapshot.file_id == link.file_id) \
        .order_by(SheetSnapshot.id.desc()).limit(KEEP_VERSIONS)
    db.execute(delete(SheetSnapshot).where(SheetSnapshot.file_id == link.file_id, SheetSnapshot.id.not_in(keep)))


def rows_of(snapshot_: SheetSnapshot) -> dict[str, list]:
    return json.loads(gzip.decompress(snapshot_.data))


def changed(db: Session, file_id, user, tab: str, cells) -> None:
    """Notes (row, col, old, new) for each cell that really changed."""
    db.add_all(SheetCellChange(file_id=file_id, tab=tab, row=r, col=c, old=old, new=new, user_id=user.id)
               for r, c, old, new in cells if old != new)
    db.flush()
    oldest = db.scalar(select(SheetCellChange.id).where(SheetCellChange.file_id == file_id)
                       .order_by(SheetCellChange.id.desc()).offset(KEEP_CHANGES).limit(1))
    if oldest is not None:
        db.execute(delete(SheetCellChange).where(SheetCellChange.file_id == file_id, SheetCellChange.id <= oldest))


def moved_to(op: str, i: int, index: int, count: int, to: int) -> int | None:
    """Where row or column `i` ends up. None when it was deleted."""
    if op.startswith("insert"):
        return i + count if i >= index else i
    if op.startswith("delete"):
        return None if index <= i < index + count else i - count if i >= index + count else i
    start = to if to < index else to - count          # where the moved block begins afterwards
    if index <= i < index + count:
        return start + (i - index)
    j = i - count if i >= index + count else i        # its place with the block taken out
    return j + count if j >= start else j


def follow(db: Session, file_id, body) -> None:
    """Keeps comments, history and saved charts with their cells after a change made from DataHub."""
    if body.op == "rename_tab":
        for model in (SheetComment, SheetCellChange, SheetView):
            db.execute(update(model).where(model.file_id == file_id, model.tab == body.tab).values(tab=body.name.strip()))
    elif body.op == "delete_tab":
        for model in (SheetComment, SheetCellChange, SheetView):
            db.execute(delete(model).where(model.file_id == file_id, model.tab == body.tab))
    elif body.op.endswith(("_rows", "_cols")):
        attr = "row" if body.op.endswith("_rows") else "col"
        for model in (SheetComment, SheetCellChange):
            for item in db.scalars(select(model).where(model.file_id == file_id, model.tab == body.tab)):
                new = moved_to(body.op, getattr(item, attr), body.index, body.count, body.to)
                if new is None:
                    db.delete(item)
                else:
                    setattr(item, attr, new)
        if attr == "col":               # charts name their columns by number
            for view in db.scalars(select(SheetView).where(SheetView.file_id == file_id, SheetView.tab == body.tab)):
                config = dict(view.config)
                for key in ("group", "value", "split"):
                    if config.get(key) is not None:
                        config[key] = moved_to(body.op, config[key], body.index, body.count, body.to)
                view.config = config
