// Selecting cells, rows and columns of the searchable table, as in Google Sheets and Excel.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "./api";
import { hold, MARK } from "./guard";

type Rect = { r1: number; c1: number; r2: number; c2: number };   // positions on the page: rows and shown columns
type Cell = { r: number; c: number };
export type Picked = { cols: number[]; rects: Rect[] };          // cols: whole columns (ids), over every filtered record
export type Figures = {
  cells: number; rows: number; columns: number; records: number; filled: number; blank: number; unique: number;
  number?: { sum: number; average: number; min: number; max: number }; date?: { earliest: string; latest: string };
  values?: string[]; text?: string;
};

const NONE: Picked = { cols: [], rects: [] };
const between = (x: number, a: number, b: number) => x >= Math.min(a, b) && x <= Math.max(a, b);
const range = (a: number, b: number) => Array.from({ length: Math.abs(b - a) + 1 }, (_, i) => Math.min(a, b) + i);
type Mods = { shiftKey: boolean; ctrlKey: boolean; metaKey: boolean };

/** `ids`: the shown columns in order. `rows`: how many rows the search found; rows are known by their position. */
export function useSelection(ids: number[], rows: number, resetRows: string, resetAll: string) {
  const [picked, setPicked] = useState<Picked>(NONE);
  const [active, setActive] = useState<Cell | null>(null);
  const [dragging, setDragging] = useState<"" | "cell" | "row" | "col">("");
  const anchor = useRef<Cell>({ r: 0, c: 0 });
  const [moved, setMoved] = useState(0);   // counts keyboard-like moves, which the table scrolls to follow
  const before = useRef<Picked>(NONE);   // what was selected before the drag in progress (Ctrl keeps it)
  useEffect(() => { setPicked((p) => ({ cols: p.cols, rects: [] })); setActive(null); }, [resetRows]);
  useEffect(() => { setPicked(NONE); setActive(null); }, [resetAll]);
  useEffect(() => {
    const up = () => setDragging("");
    window.addEventListener("mouseup", up);
    return () => window.removeEventListener("mouseup", up);
  }, []);

  const last = ids.length - 1;
  const box = (a: Cell, b: Cell): Rect => ({ r1: a.r, c1: a.c, r2: b.r, c2: b.c });
  const colsBetween = (a: number, b: number) => range(a, b).map((c) => ids[c]).filter((x) => x !== undefined);
  const add = (p: Picked, cols: number[]) => ({ cols: [...new Set([...p.cols, ...cols])], rects: p.rects });

  function start(kind: "cell" | "row" | "col", at: Cell, e: Mods) {
    const extend = e.shiftKey, more = e.ctrlKey || e.metaKey;
    before.current = more ? picked : NONE;
    if (!extend) anchor.current = at;
    setDragging(kind);
    setActive(at);
    if (kind === "col") {
      if (more && !extend && picked.cols.includes(ids[at.c])) { // Ctrl+click on a selected column lets it go
        setDragging("");
        setPicked({ ...picked, cols: picked.cols.filter((x) => x !== ids[at.c]) });
      } else setPicked(add(before.current, colsBetween(anchor.current.c, at.c)));
    } else {
      const rect = kind === "row" ? box({ r: anchor.current.r, c: 0 }, { r: at.r, c: last }) : box(anchor.current, at);
      setPicked({ cols: before.current.cols, rects: [...before.current.rects, rect] });
    }
  }
  function drag(at: Cell) {
    if (!dragging) return;
    setActive(at);
    if (dragging === "col") setPicked(add(before.current, colsBetween(anchor.current.c, at.c)));
    else {
      const rect = dragging === "row" ? box({ r: anchor.current.r, c: 0 }, { r: at.r, c: last }) : box(anchor.current, at);
      setPicked({ cols: before.current.cols, rects: [...before.current.rects, rect] });
    }
  }
  const all = () => setPicked({ cols: [...ids], rects: [] });
  const clear = () => { setPicked(NONE); setActive(null); };
  /** Arrow keys and friends. Returns true when the key was used. */
  function key(e: React.KeyboardEvent, pageSize = 20): boolean {
    const more = e.ctrlKey || e.metaKey;
    if (e.key === "Escape") { clear(); return true; }
    if (more && e.key.toLowerCase() === "a") { all(); return true; }
    if (!active) return false;
    if (e.key === " " && e.ctrlKey) { setPicked({ cols: [ids[active.c]], rects: [] }); return true; }
    if (e.key === " " && e.shiftKey) { setPicked({ cols: [], rects: [box({ r: active.r, c: 0 }, { r: active.r, c: last })] }); return true; }
    const step: Record<string, [number, number]> = {
      ArrowUp: [more ? -rows : -1, 0], ArrowDown: [more ? rows : 1, 0], ArrowLeft: [0, more ? -ids.length : -1], ArrowRight: [0, more ? ids.length : 1],
      PageUp: [-pageSize, 0], PageDown: [pageSize, 0], Home: [more ? -rows : 0, -ids.length], End: [more ? rows : 0, ids.length],
    };
    if (!step[e.key]) return false;
    const [dr, dc] = step[e.key];
    goto({ r: active.r + dr, c: active.c + dc }, e.shiftKey);
    return true;
  }
  /** Moves to a cell, or with `extend` stretches the selection to it. */
  function goto(at: Cell, extend = false) {
    const clamp = (x: number, max: number) => Math.max(0, Math.min(max, x));
    const next = { r: clamp(at.r, rows - 1), c: clamp(at.c, last) };
    if (!extend) anchor.current = next;
    setActive(next);
    setPicked({ cols: [], rects: [box(anchor.current, next)] });
    setMoved((n) => n + 1);
  }
  const stop = () => setDragging("");   // after a right-click, which selects but never drags
  const has = (r: number, c: number) => picked.cols.includes(ids[c]) || picked.rects.some((x) => between(r, x.r1, x.r2) && between(c, x.c1, x.c2));
  const hasRow = (r: number) => picked.rects.some((x) => between(r, x.r1, x.r2));
  const any = picked.cols.length > 0 || picked.rects.length > 0;
  return { picked, active, dragging: dragging !== "", any, has, hasRow, start, drag, all, clear, key, goto, stop, moved };
}

/** What the server is asked about: whole columns, blocks of rows (first and last position in the search result,
 *  so rows not fetched yet count too), and the column order on screen. */
export function request(p: Picked, ids: number[]) {
  return {
    cols: p.cols, order: ids,
    blocks: p.rects.map((x) => ({
      span: [Math.min(x.r1, x.r2), Math.max(x.r1, x.r2)],
      cols: range(x.c1, x.c2).map((c) => ids[c]).filter((n) => n !== undefined),
    })),
  };
}

export function useFigures(url: string, body: object | null): Figures | null {
  const [figures, setFigures] = useState<Figures | null>(null);
  const key = body ? JSON.stringify(body) : "";
  useEffect(() => {
    if (!key) { setFigures(null); return; }
    let live = true;
    const t = setTimeout(() => { api<Figures>(url, { method: "POST", json: JSON.parse(key) }).then((f) => live && setFigures(f)).catch(() => live && setFigures(null)); }, 150);
    return () => { live = false; clearTimeout(t); };
  }, [url, key]);
  return figures;
}

/** Copies the selection into DataHub's own clipboard (never the computer's). */
export async function copySelection(url: string, body: object) {
  navigator.clipboard?.writeText(MARK).catch(() => {});   // inside the click or key press, which browsers require
  const text = (await api<Figures>(url, { method: "POST", json: { ...body, copy_text: true } })).text ?? "";
  hold(text);
}

const num = (x: number) => x.toLocaleString(undefined, { maximumFractionDigits: 2 });
const day = (iso: string) => new Date(iso + "T00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

export function SelectionBar({ figures, onCopy, onMore, onClear }: { figures: Figures | null; onCopy: () => void; onMore: (x: number, y: number) => void; onClear: () => void }) {
  if (!figures || !figures.cells) return null;
  const item = (label: string, value: string) => <span key={label}>{label} <strong className="num">{value}</strong></span>;
  return (
    <div className="selbar" role="status">
      {[item("Cells", num(figures.cells)), item("Rows", num(figures.rows)), item("Columns", num(figures.columns)), item("Records", num(figures.records)),
        item("Filled", num(figures.filled)), item("Blank", num(figures.blank)), item("Unique", num(figures.unique))]}
      {figures.number && [item("Sum", num(figures.number.sum)), item("Average", num(figures.number.average)), item("Min", num(figures.number.min)), item("Max", num(figures.number.max))]}
      {figures.date && [item("Earliest", day(figures.date.earliest)), item("Latest", day(figures.date.latest))]}
      <span className="selbar-actions">
        <button type="button" className="btn sm" onClick={onCopy}>Copy</button>
        <button type="button" className="btn sm" onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); onMore(r.left, r.top); }}>Actions ▾</button>
        <button type="button" className="btn sm" onClick={onClear}>Clear selection</button>
      </span>
    </div>
  );
}

export type Action = { label: string; run: () => void } | "-";

/** The right-click menu. */
export function ContextMenu({ x, y, actions, onClose }: { x: number; y: number; actions: Action[]; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = box.current!;
    el.style.left = `${Math.max(8, Math.min(x, window.innerWidth - el.offsetWidth - 8))}px`;
    el.style.top = `${Math.max(8, Math.min(y, window.innerHeight - el.offsetHeight - 8))}px`;
    el.querySelector("button")?.focus();
  }, [x, y]);
  useEffect(() => {
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) onClose(); };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    window.addEventListener("scroll", away, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); window.removeEventListener("scroll", away, true); };
  }, [onClose]);
  return (
    <div ref={box} className="card ctx" role="menu">
      {actions.map((a, i) => (a === "-" ? <hr key={i} /> : <button key={a.label} type="button" role="menuitem" onClick={() => { onClose(); a.run(); }}>{a.label}</button>))}
    </div>
  );
}
