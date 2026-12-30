// The searchable table drawn like a spreadsheet: only the rows on screen are in the page, the rest are fetched as
// the person scrolls. Column letters, row numbers, frozen columns and rows, resizing and moving columns.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import type { useSelection } from "./Selection";

export type Row = { row: number; cells: string[]; hits: number[]; said?: string; paint?: Record<string, string>; notes?: number; ref?: { s: string[]; w: string[] } };
export type Head = { v: string; n: number; start: number; closed: boolean };     // a group, before the row it starts at
export type GridCol = { i: number; name: string; group: string };
export type Layout = {
  shown: string[] | null;            // the chosen columns (null: the usual ones)
  order: string[];                   // columns the person has moved, in their order
  widths: Record<string, number>;
  pins: string[];                    // frozen columns
  top: number;                       // frozen rows at the top
  density: "compact" | "comfortable";
  wrap: boolean;
  zoom: number;
  groups: { cols: string[]; open: boolean }[];
};
export const PLAIN: Layout = { shown: null, order: [], widths: {}, pins: [], top: 0, density: "compact", wrap: false, zoom: 1, groups: [] };
export const MAX_TOP = 5;
const CHUNK = 100, OVER = 8, LINE = 18;

/** Each person's own layout of one table, remembered in this browser. */
export function useLayout(key: string): [Layout, (change: Partial<Layout>) => void] {
  const read = () => { try { return { ...PLAIN, ...JSON.parse(localStorage.getItem(key) || "{}") } as Layout; } catch { return PLAIN; } };
  const [kept, setKept] = useState(() => ({ key, layout: read() }));
  if (kept.key !== key) setKept({ key, layout: read() });
  const change = (c: Partial<Layout>) => setKept((k) => {
    const layout = { ...k.layout, ...c };
    try { localStorage.setItem(k.key, JSON.stringify(layout)); } catch { /* private mode: kept until the page closes */ }
    return { key: k.key, layout };
  });
  return [kept.layout, change];
}

/** The rows of a search, fetched a block at a time. The earlier result stays on screen until the new one arrives. */
export function useRows(url: string, query: string, onError: (m: string) => void, version = "") {
  const key = `${url}\n${query}\n${version}`;
  const [data, setData] = useState<{ key: string; total: number; chunks: Map<number, Row[]>; groups?: Head[] }>({ key: "", total: 0, chunks: new Map() });
  const asked = useRef(new Set<string>());
  const wanted = useRef(key);
  wanted.current = key;
  const load = (n: number) => {
    const id = `${key}\n${n}`;
    if (!query || asked.current.has(id)) return;
    asked.current.add(id);
    api<{ total: number; rows: Row[]; groups?: Head[] }>(url, { method: "POST", json: { ...JSON.parse(query), offset: n * CHUNK, limit: CHUNK } })
      .then((r) => {
        if (wanted.current !== key) return;
        setData((d) => ({ key, total: r.total, groups: r.groups, chunks: new Map(d.key === key ? d.chunks : []).set(n, r.rows) }));
      })
      .catch((e) => { asked.current.delete(id); onError(e.message); });
  };
  useEffect(() => { asked.current.clear(); load(0); }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return {
    total: data.total,
    groups: data.groups,
    ready: data.key !== "",
    busy: data.key !== key,
    get: (pos: number): Row | undefined => data.chunks.get(Math.floor(pos / CHUNK))?.[pos % CHUNK],
    ensure: (from: number, to: number) => {
      if (data.key !== key) return;
      for (let n = Math.floor(Math.max(0, from) / CHUNK); n <= Math.floor(Math.max(0, to) / CHUNK); n++) if (!data.chunks.has(n)) load(n);
    },
  };
}
export type Rows = ReturnType<typeof useRows>;

export const letter = (n: number): string => (n >= 26 ? letter(Math.floor(n / 26) - 1) : "") + String.fromCharCode(65 + (n % 26));
const usualWidth = (name: string) => (/^(id|row)$/i.test(name) ? 90 : /message|reply|note|description/i.test(name) ? 300 : /linkedin|website|email|made from/i.test(name) ? 220 : 160);
export const widthOf = (layout: Layout, name: string) => layout.widths[name] ?? usualWidth(name);

/** The width that fits what has been loaded of one column. */
export function fitWidth(name: string, i: number, rows: Rows): number {
  const ctx = document.createElement("canvas").getContext("2d")!;
  ctx.font = `13px ${getComputedStyle(document.body).fontFamily}`;
  let w = ctx.measureText(name).width + 34;
  for (let p = 0; p < Math.min(rows.total, 500); p++) { const r = rows.get(p); if (r) w = Math.max(w, ctx.measureText(r.cells[i] || "").width); }
  return Math.round(Math.min(600, Math.max(60, w + 22)));
}

type Sel = ReturnType<typeof useSelection>;
type Props = {
  cols: GridCol[];                 // the columns on screen, frozen ones first
  layout: Layout; change: (c: Partial<Layout>) => void;
  rows: Rows; sel: Sel; wide: boolean; full: boolean;
  resetKey: string;                // a new search: back to the top
  number: (pos: number, row: Row) => number;
  head: (c: GridCol) => React.ReactNode;           // name, sort mark and filter button
  sorted: (i: number) => "ascending" | "descending" | "none";
  cell: (r: Row, c: GridCol, first: boolean) => React.ReactNode;
  onOpen: (pos: number) => void;
  onMenu: (x: number, y: number) => void;
  onMove: (moving: number[], before: number | null) => void;
  onKey: (e: React.KeyboardEvent, page: number) => void;
  onGroup: (value: string) => void;                // open or close a group
  top: React.MutableRefObject<number>;             // told which row is at the top
  jump: { pos: number; n: number } | null;         // bring this row to the top
};

export default function Grid(p: Props) {
  const { cols, layout, rows, sel, wide } = p;
  const z = layout.zoom;
  const base = Math.round((layout.wrap ? (layout.density === "compact" ? 62 : 80) : layout.density === "compact" ? 28 : 40) * z);
  const widths = cols.map((c) => Math.round(widthOf(layout, c.name) * z));
  const numW = Math.round(56 * z);
  const pinned = cols.map((c) => layout.pins.includes(c.name));
  const left = widths.map((_, n) => numW + widths.slice(0, n).reduce((a, w, k) => a + (pinned[k] ? w : 0), 0));

  const box = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLTableSectionElement>(null);
  const [view, setView] = useState({ top: 0, height: 600 });
  const [tall, setTall] = useState<Map<number, number>>(new Map());   // rows the person has dragged taller
  const [over, setOver] = useState<number | null>(null);             // where a dragged column would land
  useEffect(() => { setTall(new Map()); if (box.current) box.current.scrollTop = 0; setView((v) => ({ ...v, top: 0 })); }, [p.resetKey]);
  useEffect(() => {
    const el = box.current!;
    const seen = new ResizeObserver(() => setView((v) => ({ ...v, height: el.clientHeight })));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);

  const heads = rows.groups ?? [];
  const headRow = Math.round(30 * z);
  const headsBefore = (pos: number) => { let n = 0; while (n < heads.length && heads[n].start <= pos) n++; return n; };
  const frozenRows = heads.length ? 0 : Math.min(layout.top, MAX_TOP, rows.total);
  const extra = useMemo(() => [...tall.entries()].filter(([k]) => k >= frozenRows).sort((a, b) => a[0] - b[0]), [tall, frozenRows]);
  const height = (pos: number) => tall.get(pos) ?? base;
  const plain = (pos: number) => (pos - frozenRows) * base + extra.reduce((a, [k, h]) => (k < pos ? a + h - base : a), 0);
  const offset = (pos: number) => plain(pos) + headRow * headsBefore(pos);   // where the row is, below the headings
  const at = (y: number) => {
    let lo = frozenRows, hi = Math.max(frozenRows, rows.total - 1);
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (offset(mid) <= y) lo = mid; else hi = mid - 1; }
    return lo;
  };
  const first = Math.max(frozenRows, at(view.top) - OVER);
  const last = Math.min(rows.total - 1, at(view.top + view.height) + OVER);
  useEffect(() => { if (rows.total) rows.ensure(first, Math.max(first, last)); });

  p.top.current = at(view.top);
  useLayoutEffect(() => {
    const el = box.current;
    if (el && p.jump) { el.scrollTop = Math.max(0, offset(p.jump.pos)); setView((v) => ({ ...v, top: el.scrollTop })); }
  }, [p.jump?.n]); // eslint-disable-line react-hooks/exhaustive-deps

  // keep the active cell on screen while moving with the keyboard
  const active = sel.active;
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !active) return;
    const headH = head.current?.offsetHeight ?? 0;
    if (active.r >= frozenRows) {
      const y = offset(active.r), space = el.clientHeight - headH;
      if (y < el.scrollTop) el.scrollTop = y;
      else if (y + height(active.r) > el.scrollTop + space) el.scrollTop = y + height(active.r) - space;
    }
    if (!pinned[active.c]) {
      const x = numW + widths.slice(0, active.c).reduce((a, w) => a + w, 0);
      const stuck = numW + widths.reduce((a, w, k) => a + (pinned[k] ? w : 0), 0);
      if (x - stuck < el.scrollLeft) el.scrollLeft = x - stuck;
      else if (x + widths[active.c] > el.scrollLeft + el.clientWidth) el.scrollLeft = x + widths[active.c] - el.clientWidth;
    }
  }, [sel.moved]); // eslint-disable-line react-hooks/exhaustive-deps

  const focus = () => box.current?.focus({ preventScroll: true });
  const none = { shiftKey: false, ctrlKey: false, metaKey: false };

  /** Follows the pointer while a column or row edge is dragged. */
  function stretch(e: React.PointerEvent, from: number, set: (size: number) => void, axis: "clientX" | "clientY", min: number) {
    e.preventDefault(); e.stopPropagation();
    const start = e[axis];
    const move = (m: PointerEvent) => set(Math.round(Math.max(min, Math.min(900, from + (m[axis] - start) / z))));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  const line = (pos: number, frozen: boolean, stickTop: number) => {
    const r = rows.get(pos);
    const h = height(pos);
    const lines = layout.wrap || tall.has(pos) ? Math.max(1, Math.floor((h - 6) / (LINE * z))) : 1;
    const style = frozen ? { top: stickTop } : undefined;
    return (
      <tr key={pos} className={frozen ? "frow" : r?.paint?.row ? `hl-${r.paint.row}` : undefined} aria-rowindex={pos + 1}
        onClick={wide ? undefined : () => p.onOpen(pos)} onDoubleClick={wide ? () => p.onOpen(pos) : undefined}>
        <th scope="row" className={`rowno${sel.hasRow(pos) ? " sel" : ""}`} style={{ ...style, height: h }}
          onMouseDown={(e) => { if (wide && e.button === 0) { e.preventDefault(); focus(); sel.start("row", { r: pos, c: 0 }, e); } }}
          onMouseEnter={() => sel.drag({ r: pos, c: 0 })}
          onContextMenu={(e) => { if (!wide) return; e.preventDefault(); if (!sel.hasRow(pos)) sel.start("row", { r: pos, c: 0 }, none); sel.stop(); p.onMenu(e.clientX, e.clientY); }}>
          {r ? p.number(pos, r) : pos + 1}
          {!!r?.notes && <span className="vnote" title={`${r.notes} open ${r.notes === 1 ? "comment" : "comments"}`} aria-label="Has comments" />}
          <span className="vsize row" title="Drag to change the height" onPointerDown={(e) => stretch(e, h / z, (s) => setTall((m) => new Map(m).set(pos, Math.round(s * z))), "clientY", 24)} />
        </th>
        {cols.map((c, n) => (
          <td key={c.i} title={r?.cells[c.i]} style={{ ...style, ...(pinned[n] ? { left: left[n] } : {}), height: h }}
            className={`${r?.paint?.[c.i] || r?.paint?.row ? `hl-${r.paint[c.i] ?? r.paint.row} ` : ""}${pinned[n] ? "fcol " : ""}${sel.has(pos, n) ? "sel " : ""}${active?.r === pos && active.c === n ? "act" : ""}`}
            onMouseDown={(e) => { if (wide && e.button === 0 && !(e.target as HTMLElement).closest("a")) { e.preventDefault(); focus(); sel.start("cell", { r: pos, c: n }, e); } }}
            onMouseEnter={() => sel.drag({ r: pos, c: n })}
            onContextMenu={(e) => { if (!wide) return; e.preventDefault(); if (!sel.has(pos, n)) sel.start("cell", { r: pos, c: n }, none); sel.stop(); p.onMenu(e.clientX, e.clientY); }}>
            <div className="vcell" style={lines > 1 ? { WebkitLineClamp: lines, maxHeight: lines * LINE * z } : { whiteSpace: "nowrap", display: "block" }}>
              {r ? p.cell(r, c, n === 0) : <span className="small">…</span>}
            </div>
          </td>
        ))}
      </tr>
    );
  };

  const groupRow = (h: Head) => (
    <tr key={`g${h.v}`} className="vhead">
      <th colSpan={cols.length + 1} style={{ height: headRow }}>
        <button type="button" aria-expanded={!h.closed} onClick={() => p.onGroup(h.v)}>
          <span aria-hidden>{h.closed ? "▸" : "▾"}</span> <strong>{h.v || "(Blanks)"}</strong> <span className="small">{h.n.toLocaleString()} {h.n === 1 ? "record" : "records"}</span>
        </button>
      </th>
    </tr>
  );
  const body: React.ReactNode[] = [];
  {
    const wholeHeight = plain(rows.total) + headRow * heads.length;
    let drawn = plain(first) + headRow * heads.filter((h) => h.start < first).length;    // how much is above the first drawn
    if (drawn > 0) body.push(<tr key="above" className="vgap" aria-hidden><td colSpan={cols.length + 1} style={{ height: drawn }} /></tr>);
    for (let pos = first; pos <= last; pos++) {
      for (const h of heads) if (h.start === pos) body.push(groupRow(h));
      body.push(line(pos, false, 0));
      drawn = offset(pos) + height(pos);
    }
    if (last >= rows.total - 1) for (const h of heads) { if (h.start === rows.total) { body.push(groupRow(h)); drawn += headRow; } }
    if (wholeHeight > drawn && rows.total > 0) body.push(<tr key="below" className="vgap" aria-hidden><td colSpan={cols.length + 1} style={{ height: wholeHeight - drawn }} /></tr>);
  }
  const [headH, setHeadH] = useState(52);
  useLayoutEffect(() => {
    const h = [...(head.current?.querySelectorAll<HTMLTableRowElement>("tr:not(.frow)") ?? [])].reduce((a, tr) => a + tr.offsetHeight, 0);
    if (h && h !== headH) setHeadH(h);
  });
  const groups = cols.some((c) => c.group) && !pinned.some(Boolean)
    ? cols.reduce<{ name: string; n: number }[]>((a, c) => { const g = a[a.length - 1]; if (g && g.name === c.group) g.n++; else a.push({ name: c.group, n: 1 }); return a; }, [])
    : [];
  const total = numW + widths.reduce((a, w) => a + w, 0);
  let stickTop = headH;

  return (
    <div ref={box} className={`vscroll${p.full ? " full" : ""}`} tabIndex={0} role="region" aria-label="Table"
      onScroll={(e) => { const top = e.currentTarget.scrollTop; setView((v) => (Math.abs(v.top - top) < 4 ? v : { ...v, top })); }}
      onMouseMove={(e) => {   // selecting past the edge scrolls on
        if (!sel.dragging) return;
        const el = box.current!, r = el.getBoundingClientRect();
        if (e.clientY > r.bottom - 30) el.scrollTop += 24; else if (e.clientY < r.top + headH + 20) el.scrollTop -= 24;
        if (e.clientX > r.right - 30) el.scrollLeft += 24; else if (e.clientX < r.left + numW + 20) el.scrollLeft -= 24;
      }}
      onKeyDown={(e) => { if (!["BUTTON", "INPUT", "SELECT"].includes((e.target as HTMLElement).tagName)) p.onKey(e, Math.max(1, Math.floor((view.height - headH) / base) - 1)); }}>
      <table className={`grid-table vgrid${wide ? " selectable" : ""}`} style={{ width: total, fontSize: 13 * z }} aria-rowcount={rows.total}>
        <colgroup><col style={{ width: numW }} />{widths.map((w, n) => <col key={cols[n].i} style={{ width: w }} />)}</colgroup>
        <thead ref={head}>
          {groups.length > 0 && <tr className="vgroups"><th className="rowno" />{groups.map((g, n) => <th key={n} colSpan={g.n}><span>{g.name}</span></th>)}</tr>}
          <tr className="vletters">
            <th className="rowno"><button type="button" title="Select everything" aria-label="Select everything" onClick={sel.all}>◢</button></th>
            {cols.map((c, n) => (
              <th key={c.i} className={`${pinned[n] ? "fcol " : ""}${sel.picked.cols.includes(c.i) ? "sel" : ""}`} style={pinned[n] ? { left: left[n] } : undefined}
                onMouseDown={(e) => { if (wide && e.button === 0 && !(e.target as HTMLElement).closest(".vsize")) { e.preventDefault(); focus(); sel.start("col", { r: 0, c: n }, e); } }}
                onMouseEnter={() => sel.drag({ r: 0, c: n })}>{letter(n)}</th>
            ))}
          </tr>
          <tr className="vnames">
            <th className="rowno" />
            {cols.map((c, n) => {
              const picked = sel.picked.cols.includes(c.i);
              return (
                <th key={c.i} scope="col" aria-sort={p.sorted(c.i)} draggable={wide && picked}
                  className={`${pinned[n] ? "fcol " : ""}${picked ? "sel " : ""}${over === n ? "drop" : ""}`} style={pinned[n] ? { left: left[n] } : undefined}
                  title={picked ? "Drag to move" : c.name}
                  onMouseDown={(e) => {
                    if (!wide || e.button !== 0 || (e.target as HTMLElement).closest(".cm-open,.vsize")) return;
                    focus();
                    if (picked && !e.shiftKey && !e.ctrlKey && !e.metaKey) return;   // this may be the start of a move
                    e.preventDefault(); sel.start("col", { r: 0, c: n }, e);
                  }}
                  onMouseEnter={() => sel.drag({ r: 0, c: n })}
                  onDragStart={(e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/x-datahub-column", String(c.i)); }}
                  onDragOver={(e) => { if (e.dataTransfer.types.includes("text/x-datahub-column")) { e.preventDefault(); setOver(n); } }}
                  onDragEnd={() => setOver(null)}
                  onDrop={(e) => { e.preventDefault(); setOver(null); p.onMove(sel.picked.cols, c.i); }}
                  onContextMenu={(e) => { if (!wide) return; e.preventDefault(); if (!picked) sel.start("col", { r: 0, c: n }, none); sel.stop(); p.onMenu(e.clientX, e.clientY); }}>
                  {p.head(c)}
                  <span className="vsize col" title="Drag to resize; double-click to fit"
                    onPointerDown={(e) => stretch(e, widthOf(layout, c.name), (w) => p.change({ widths: { ...layout.widths, [c.name]: w } }), "clientX", 50)}
                    onDoubleClick={() => p.change({ widths: { ...layout.widths, [c.name]: fitWidth(c.name, c.i, rows) } })} />
                </th>
              );
            })}
          </tr>
          {Array.from({ length: frozenRows }, (_, pos) => { const l = line(pos, true, stickTop); stickTop += height(pos); return l; })}
        </thead>
        <tbody>
          {body}
          {rows.ready && rows.total === 0 && heads.length === 0 && <tr><td colSpan={cols.length + 1} className="empty">No record matches. Try fewer words or remove a filter.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
