import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import ColumnMenu from "../ColumnMenu";
import SavedViews, { ViewState } from "../SavedViews";
import { ColType, describe, Filter, Sort } from "../filters";
import { Action, ContextMenu, copySelection, request, SelectionBar, useFigures, useSelection } from "../Selection";
import Grid, { fitWidth, GridCol, MAX_TOP, PLAIN, Row, useLayout, useRows } from "../Grid";

type Col = { i: number; name: string; group: string; kind: "text" | "choice" | "number" | "date"; type?: ColType; filled: number; sensitive: boolean; activity?: boolean; values?: string[]; min?: number | string; max?: number | string };
export type Info = {
  project: { id: string; name: string }; can_reveal: boolean; sources: { id: string; name: string; note: string }[];
  file: { id: string; name: string } | null; tab: string; others: string[]; activity: { tab: string; rows: number; linked: number; note: string }[]; columns: Col[]; total: number; problems: string[]; master?: any; can_rebuild?: boolean;
};
const WIDE = window.matchMedia("(min-width:701px)");  // selecting is for computers; on a phone a tap opens the record
const ZOOMS = [0.75, 0.9, 1, 1.1, 1.25, 1.5];
const SHORTCUTS: [string, string][] = [["Move", "Arrow keys, Page Up / Down, Home / End"], ["Jump to the edge", "Ctrl or ⌘ + arrows, Home, End"],
  ["Extend the selection", "Shift + any of the above, or Shift + click"], ["Add to the selection", "Ctrl or ⌘ + click"], ["Select column / row", "Ctrl + Space / Shift + Space"],
  ["Select everything", "Ctrl or ⌘ + A"], ["Copy inside DataHub", "Ctrl or ⌘ + C"], ["Open the record", "Enter"], ["Hide selected columns", "Ctrl or ⌘ + Alt + 0"],
  ["Show all columns", "Ctrl or ⌘ + Shift + 0"], ["Full screen", "Ctrl or ⌘ + Shift + F"], ["Close, clear", "Esc"]];
const escapeRe = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Shows a cell with the searched words marked. */
function Hl({ text, words }: { text: string; words: string[] }) {
  if (!text || words.length === 0) return <>{text}</>;
  const parts = text.split(new RegExp(`(${words.map(escapeRe).join("|")})`, "ig"));
  return <>{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}</>;
}

type Thread = { messages: { stage?: string; date: string; status: string; message: string; reply?: string; note?: string; also?: string[]; file: string; tab: string; row: number }[]; sources: [string, string, number][] };

export default function Records() {
  const { projectId } = useParams();
  return <RecordsPanel projectId={projectId!} mode="records" />;
}

export type MasterView = "people" | "companies" | "firmographics" | "messages";

/** The searchable table. `mode` "master" shows the project's master sheet (merged, view-only) instead of one of its spreadsheets. */
export function RecordsPanel({ projectId, projects = "", mode, view = "people", onLoaded }: { projectId: string; projects?: string; mode: "records" | "master"; view?: MasterView; onLoaded?: (d: Info) => void }) {
  const { toast, me } = useApp();
  const master = mode === "master";
  const base = projects ? "/master/combined" : `/projects/${projectId}/${master ? "master" : "records"}`;
  const which = projects ? `&projects=${projects}` : "";  // several projects in one master sheet
  const [fileId, setFileId] = useState("");
  const vq = master ? `view=${view}${which}` : "";
  const info = useLoad<Info>(() => api(`${base}${fileId ? `?file_id=${fileId}` : vq ? `?${vq}` : ""}`), [base, fileId, vq]);
  const [thread, setThread] = useState<Thread | null>(null);
  const [people, setPeople] = useState<{ id: string; name: string; title: string; messages: string; replies: string; status: string }[] | null>(null);
  const d = info.data;
  const [q, setQ] = useState("");
  const [sent, setSent] = useState("");
  const [filters, setFilters] = useState<Filter[]>([]);
  const [menu, setMenu] = useState<{ col: number; anchor: DOMRect | null } | null>(null);
  const [sorts, setSorts] = useState<Sort[]>([]);
  const [layout, change] = useLayout(`dh-grid:${me.id}:${mode}:${projects || projectId}:${master ? view : fileId}`);
  const [openPos, setOpenPos] = useState<number | null>(null);   // the record in the side panel, by its place in the list
  const [shown, setShown] = useState<Row | null>(null);
  const [full, setFull] = useState(false);
  const [keys, setKeys] = useState(false);

  useEffect(() => { const t = setTimeout(() => setSent(q), 250); return () => clearTimeout(t); }, [q]);
  useEffect(() => { setFilters([]); setSorts([]); setMenu(null); setQ(""); setSent(""); }, [d?.file?.id, view]);
  const query = d?.file ? JSON.stringify({ file_id: master ? null : d.file.id, q: sent, sorts, filters }) : "";
  const rows = useRows(`${base}/search${vq ? `?${vq}` : ""}`, query, toast);
  useEffect(() => { setOpenPos(null); }, [query]);
  useEffect(() => {
    if (openPos === null) { setShown(null); return; }
    const r = rows.get(openPos);
    if (r) setShown((was) => (was?.row === r.row ? was : r)); else rows.ensure(openPos, openPos);
  });
  useEffect(() => { if (info.data && onLoaded) onLoaded(info.data); }, [info.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setThread(null);
    setPeople(null);
    const id = master && shown && d?.columns[0]?.name === "ID" ? shown.cells[0] : "";
    if (!id) return;
    let live = true;
    if (view === "companies") {
      api<{ people: any[] }>(`${base}/people?company=${encodeURIComponent(id)}${which}`).then((t) => live && setPeople(t.people)).catch(() => {});
      return () => { live = false; };
    }
    api<Thread>(`${base}/messages?prospect=${encodeURIComponent(id)}${which}`).then((t) => live && setThread(t)).catch(() => {});
    return () => { live = false; };
  }, [shown?.row, base]); // eslint-disable-line react-hooks/exhaustive-deps

  const [wide, setWide] = useState(WIDE.matches);
  useEffect(() => { const f = () => setWide(WIDE.matches); WIDE.addEventListener("change", f); return () => WIDE.removeEventListener("change", f); }, []);
  const [ctx, setCtx] = useState<{ x: number; y: number } | null>(null);
  const shownIds = useRef<number[]>([]);   // the columns on screen, worked out below
  const [ids, setIds] = useState<number[]>([]);
  useEffect(() => { if (shownIds.current.join() !== ids.join()) setIds(shownIds.current); });
  const sel = useSelection(ids, rows.total, query, `${base}|${vq}|${d?.file?.id ?? ""}|${ids.join()}`);
  const scope = { file_id: master ? null : d?.file?.id ?? null, q: sent, filters, sorts };
  const selectUrl = `${base}/select${vq ? `?${vq}` : ""}`;
  const selected = wide && sel.any ? { ...scope, ...request(sel.picked, ids) } : null;
  const figures = useFigures(selectUrl, sel.dragging ? null : selected);
  const copy = () => {
    if (!selected) return;
    copySelection(selectUrl, selected).catch((e) => toast(e.message || "Could not copy"));
  };

  useEffect(() => { if (openPos !== null && sel.active) setOpenPos(sel.active.r); }, [sel.active?.r]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) return info.error ? <div className="card empty">{/not found/i.test(info.error) ? "This project was not found, or you do not have access to it." : info.error} <Link to="/">Back to projects</Link></div> : <Status error="" loading />;
  const cols = d.columns;
  const filtered = new Set(filters.map((f) => f.col));
  const pick = (g: string, n: number) => cols.filter((c) => c.group === g && c.filled > 0).slice(0, n);  // in the master the main columns are always shown, as long as something is in them
  const firstColumns = master
    ? view === "firmographics" || view === "messages"
      ? cols
      : view === "companies"
      ? [...cols.filter((c) => c.name === "ID" || c.name === "From project"), ...pick("Firmographics", 4), ...cols.filter((c) => c.group === "Outreach")]
      : [...cols.filter((c) => c.name === "ID" || c.name === "From project"), ...pick("Person", 3), ...pick("Firmographics", 3), ...cols.filter((c) => ["Messages", "Replies", "Latest status", "Completeness %"].includes(c.name))]
    : cols.filter((c) => !c.activity && c.filled >= 0.3).slice(0, 8);
  const chosen = layout.shown ? cols.filter((c) => layout.shown!.includes(c.name)).slice(0, 200)
    : [...firstColumns, ...cols.filter((c) => (filtered.has(c.i) || sorts.some((x) => x.col === c.i)) && !firstColumns.includes(c))];  // a column you filter or sort on is shown, to see why a row matched
  const place = (c: Col) => { const n = layout.order.indexOf(c.name); return n < 0 ? layout.order.length : n; };
  const ordered = layout.order.length ? [...chosen].sort((a, b) => place(a) - place(b)) : chosen;
  const closed = new Set(layout.groups.filter((g) => !g.open).flatMap((g) => g.cols));
  const open = ordered.filter((c) => !closed.has(c.name));
  const visible = [...open.filter((c) => layout.pins.includes(c.name)), ...open.filter((c) => !layout.pins.includes(c.name))];
  shownIds.current = visible.map((c) => c.i);
  const byIndex = (i: number) => cols.find((c) => c.i === i)!;
  const typeOf = (c: Col): ColType => c.type ?? (c.kind === "number" || c.kind === "date" ? c.kind : "text");
  const words = sent.split(/\s+/).filter(Boolean);
  const wordsFor = (i: number) => {
    const f = filters.find((x) => x.col === i);
    const extra = f?.op === "cond" ? f.conds.filter((c) => c.op === "contains" && typeOf(byIndex(i)) === "text").map((c) => c.a.trim()).filter(Boolean) : [];
    return extra.length ? [...words, ...extra] : words;
  };
  const apply = (col: number, f: Filter | null) => setFilters((all) => [...all.filter((x) => x.col !== col), ...(f ? [f] : [])]);
  const sortColumn = (col: number, dir: "asc" | "desc" | null, add: boolean) => {
    setSorts((all) => {
      const next = dir ? { col, dir } : null;
      if (!add) return next ? [next] : all.filter((x) => x.col !== col);
      return [...all.filter((x) => x.col !== col), ...(next ? [next] : [])].slice(-5);
    });
  };
  const names = (list: number[]) => list.map((i) => byIndex(i).name);
  const hide = (list: number[]) => {
    const gone = new Set(names(list));
    change({ shown: ordered.filter((c) => !gone.has(c.name)).map((c) => c.name), pins: layout.pins.filter((n) => !gone.has(n)) });
    sel.clear();
  };
  const showAll = () => change({ shown: cols.map((c) => c.name), groups: layout.groups.map((g) => ({ ...g, open: true })) });
  const pin = (i: number) => { const n = byIndex(i).name; change({ pins: layout.pins.includes(n) ? layout.pins.filter((x) => x !== n) : [...layout.pins, n] }); };
  /** Puts the moved columns where they were dropped: before that column, or after it when they came from its left. */
  const move = (moving: number[], target: number | null) => {
    if (target === null || moving.includes(target)) return;
    const order = ordered.map((c) => c.name);
    const list = names(moving), rest = order.filter((n) => !list.includes(n));
    const to = byIndex(target).name, after = order.indexOf(list[0]) < order.indexOf(to);
    rest.splice(rest.indexOf(to) + (after ? 1 : 0), 0, ...order.filter((n) => list.includes(n)));
    change({ order: rest });
    sel.clear();
  };
  // saved views keep columns by name, so they still fit after the sheet changes
  const state = (): ViewState => ({
    q, frozen: layout.pins[layout.pins.length - 1] ?? null, pins: layout.pins, top: layout.top, columns: layout.shown || layout.order.length ? ordered.map((c) => c.name) : null,
    filters: filters.map((f) => ({ ...f, col: byIndex(f.col).name })), sorts: sorts.map((x) => ({ col: byIndex(x.col).name, dir: x.dir })),
  });
  const openView = (v: ViewState) => {
    const at = (name: string) => cols.find((c) => c.name === name && (d.can_reveal || !c.sensitive))?.i;
    const known = <T extends { col: string }>(list: T[]) => list.flatMap((x) => (at(x.col) === undefined ? [] : [{ ...x, col: at(x.col)! }]));
    setFilters(known(v.filters ?? []) as Filter[]);
    setSorts(known(v.sorts ?? []) as Sort[]);
    change({ shown: v.columns ?? null, order: v.columns ?? [], pins: v.pins ?? (v.frozen ? [v.frozen] : []), top: v.top ?? 0 });
    setQ(v.q ?? ""); setSent(v.q ?? "");
  };
  const reset = () => { setFilters([]); setSorts([]); };
  const openRecord = (pos: number) => { setOpenPos(pos); if (wide) sel.goto({ r: pos, c: sel.active?.c ?? 0 }); };
  const step = (by: number) => openPos !== null && openRecord(Math.max(0, Math.min(rows.total - 1, openPos + by)));

  // what the right-click menu offers for the selection
  const selectedCols = [...new Set([...sel.picked.cols, ...sel.picked.rects.flatMap((x) => ids.slice(Math.min(x.c1, x.c2), Math.max(x.c1, x.c2) + 1))])];
  const activeCol = sel.active && byIndex(ids[sel.active.c]) ? byIndex(ids[sel.active.c]) : selectedCols.length ? byIndex(selectedCols[0]) : null;
  const actions = (): Action[] => {
    const list: Action[] = [];
    list.push({ label: "Copy", run: copy }, "-");
    if (figures?.values && selectedCols.length === 1) {
      const col = selectedCols[0], values = figures.values;
      list.push({ label: "Show only these values", run: () => apply(col, { col, op: "in", values }) },
        { label: "Leave these values out", run: () => { const now = filters.find((f) => f.col === col); apply(col, { col, op: "not_in", values: [...new Set([...(now?.op === "not_in" ? now.values : []), ...values])] }); } });
    }
    if (activeCol && (d.can_reveal || !activeCol.sensitive)) {
      const c = activeCol;
      list.push({ label: `Sort by ${c.name} ↑`, run: () => sortColumn(c.i, "asc", false) }, { label: `Sort by ${c.name} ↓`, run: () => sortColumn(c.i, "desc", false) },
        { label: `Filter ${c.name}…`, run: () => setMenu({ col: c.i, anchor: ctx ? new DOMRect(ctx.x, ctx.y, 0, 0) : null }) });
    }
    if (selectedCols.length) {
      const at = visible.findIndex((c) => c.i === selectedCols[0]);
      list.push("-");
      list.push({ label: layout.pins.includes(byIndex(selectedCols[0]).name) ? "Unfreeze column" : `Freeze ${selectedCols.length === 1 ? "this column" : "these columns"}`, run: () => {
        const n = names(selectedCols), on = layout.pins.includes(n[0]);
        change({ pins: on ? layout.pins.filter((x) => !n.includes(x)) : [...new Set([...layout.pins, ...n])] });
        sel.clear();
      } });
      list.push({ label: "Fit to content", run: () => change({ widths: { ...layout.widths, ...Object.fromEntries(selectedCols.map((i) => [byIndex(i).name, fitWidth(byIndex(i).name, i, rows)])) } }) });
      if (at > 0) list.push({ label: "Move left", run: () => move(selectedCols, visible[at - 1].i) });
      if (at + selectedCols.length < visible.length) list.push({ label: "Move right", run: () => move(selectedCols, visible[at + selectedCols.length].i) });
      if (selectedCols.length > 1) list.push({ label: "Group these columns", run: () => {
        const n = names(selectedCols);
        change({ groups: [...layout.groups.filter((g) => !g.cols.some((x) => n.includes(x))), { cols: n, open: true }] });
      } });
      if (selectedCols.length < visible.length) list.push({ label: selectedCols.length === 1 ? "Hide this column" : `Hide ${selectedCols.length} columns`, run: () => hide(selectedCols) });
    }
    if (sel.active) {
      const at = sel.active.r;
      list.push("-");
      if (at < MAX_TOP) list.push({ label: `Freeze rows 1 to ${at + 1}`, run: () => change({ top: at + 1 }) });
      if (layout.top) list.push({ label: "Unfreeze rows", run: () => change({ top: 0 }) });
      list.push({ label: "Open this record", run: () => openRecord(at) });
    }
    list.push({ label: "Clear selection", run: sel.clear });
    return list;
  };
  const onKey = (e: React.KeyboardEvent, pageSize: number) => {
    const more = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (more && k === "c" && sel.any) copy();
    else if (more && e.shiftKey && k === "f") setFull(!full);
    else if (more && e.altKey && e.code === "Digit0" && selectedCols.length && selectedCols.length < visible.length) hide(selectedCols);
    else if (more && e.shiftKey && e.code === "Digit0") showAll();
    else if (e.key === "Enter" && sel.active) openRecord(sel.active.r);
    else if (e.key === "Escape" && openPos !== null) setOpenPos(null);
    else if (e.key === "Escape" && !sel.any && full) setFull(false);
    else if (!wide || !sel.key(e, pageSize)) {
      if (!sel.active && rows.total && ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) sel.goto({ r: 0, c: 0 }); else return;
    }
    e.preventDefault();
  };
  const total = rows.total;
  const title = (r: Row) => {  // a record is headed by who or what it is about
    if (!master) return `Row ${r.row}`;
    const at = (name: string) => r.cells[cols.findIndex((c) => c.name === name)] || "";
    const by = view === "messages" ? at("Person") : view === "people" ? at("ID") : at("Company");
    return by || at("ID") || `Row ${r.row}`;
  };
  const hiddenCount = cols.length - ordered.length;
  const gridCols: GridCol[] = visible.map((c) => ({ i: c.i, name: c.name, group: c.group }));
  const head = (c: GridCol) => {
    const by = sorts.find((x) => x.col === c.i), on = filtered.has(c.i), usable = d.can_reveal || !byIndex(c.i).sensitive;
    return (
      <span className={`cm-head${on ? " on" : ""}`}>
        <span className="vname">{c.name}</span>{by && <span aria-hidden>{by.dir === "asc" ? "↑" : "↓"}</span>}
        {usable && <button type="button" className={`cm-open${on ? " on" : ""}`} aria-label={`${c.name}: sort and filter${on ? " (filtered)" : ""}`} onClick={(e) => setMenu({ col: c.i, anchor: e.currentTarget.getBoundingClientRect() })}>
          {on ? <svg aria-hidden viewBox="0 0 16 16" width="13" height="13"><path d="M2 3h12L9.500 8.500V13l-3-1.500v-3z" fill="currentColor" /></svg> : <span aria-hidden>▾</span>}
        </button>}
      </span>);
  };
  const cell = (r: Row, c: GridCol, firstCol: boolean) => {
    const elsewhere = firstCol ? r.hits.filter((h) => !visible.some((v) => v.i === h)) : [];
    return <>
      {r.cells[c.i] ? <Hl text={r.cells[c.i]} words={wordsFor(c.i)} /> : <span className="small">—</span>}
      {elsewhere.length > 0 && <span className="small"> · also in {elsewhere.map((h) => byIndex(h).name).join(", ")}</span>}
    </>;
  };

  return (
    <div className="stack wide" style={{ gap: 14 }}>
      {!master && <div className="small"><Link to={`/projects/${d.project.id}`}>{d.project.name}</Link> / Search</div>}
      {!master && <div className="row between" style={{ flexWrap: "wrap" }}>
        <div>
          <h1 style={{ margin: 0 }}>Search the main list</h1>
          {d.file ? <div className="sub">Searching the tab <strong>{d.tab}</strong> of {d.file.name} · {d.total.toLocaleString()} records{d.others.length > 0 && <> · other tabs ({d.others.join(", ")}) are not searched</>}</div>
            : <div className="sub">This project has no spreadsheet to search yet.</div>}
        </div>
        {d.sources.length > 1 && (
          <select aria-label="Spreadsheet" value={fileId || d.file?.id || ""} onChange={(e) => setFileId(e.target.value)}>
            {d.sources.map((s) => <option key={s.id} value={s.id} disabled={!!s.note}>{s.name}{s.note ? ` (${s.note})` : ""}</option>)}
          </select>
        )}
      </div>}

      {d.file && d.activity.length > 0 && (
        <div className="small">Activity tabs used as filters: {d.activity.map((a) => `${a.tab} (${a.linked} of ${a.rows} rows tied to a company${a.note ? `; ${a.note}` : ""})`).join(" · ")}</div>
      )}

      {info.error && <div className="error">{info.error}</div>}
      {d.problems.length > 0 && <div className="error">{d.problems.map((p, i) => <div key={i}>{p}</div>)}</div>}

      {!d.file && !info.error && d.problems.length === 0 && !(master && (projects || d.master?.stale)) && <div className="card empty">Upload a spreadsheet to the project, or link a Google Sheet, and its main list appears here. <Link to={`/projects/${d.project.id}`}>Go to the files</Link></div>}

      {d.file && (
        <>
          <div className="card pad stack" style={{ gap: 10 }}>
            <div className="row" style={{ flexWrap: "wrap" }}>
              <input type="search" style={{ flex: "1 1 280px" }} aria-label="Search all columns" placeholder="Search every column… (every word must match)" value={q} onChange={(e) => setQ(e.target.value)} />
              <select aria-label="Filter or sort a column" value="" onChange={(e) => e.target.value !== "" && setMenu({ col: Number(e.target.value), anchor: e.target.getBoundingClientRect() })}>
                <option value="">Filter or sort a column…</option>
                <optgroup label={`Columns of ${d.tab}`}>
                  {cols.filter((c) => !c.activity && (d.can_reveal || !c.sensitive)).map((c) => <option key={c.i} value={c.i}>{c.group ? `${c.group} · ` : ""}{c.name}</option>)}
                </optgroup>
                {Array.from(new Set(cols.filter((c) => c.activity).map((c) => c.group))).map((g) => (
                  <optgroup key={g} label={`Activity: ${g}`}>
                    {cols.filter((c) => c.activity && c.group === g).map((c) => <option key={c.i} value={c.i}>{c.name.replace(`${g}: `, "")}</option>)}
                  </optgroup>
                ))}
              </select>
              <details style={{ position: "relative" }}>
                <summary className="btn">Columns</summary>
                <div className="card pad stack" style={{ position: "absolute", right: 0, zIndex: 5, gap: 4, maxHeight: 320, overflow: "auto", minWidth: 220, boxShadow: "var(--shadow-pop)" }}>
                  {cols.map((c) => (
                    <label key={c.i} className="row" style={{ gap: 8 }}>
                      <input type="checkbox" checked={ordered.some((v) => v.i === c.i)} onChange={(e) => change({ shown: e.target.checked ? [...ordered.map((x) => x.name), c.name] : ordered.filter((x) => x.i !== c.i).map((x) => x.name) })} />
                      {c.name}
                    </label>
                  ))}
                </div>
              </details>
            </div>
            {!projects && <SavedViews projectId={d.project.id} scope={master ? view : "records"} current={state} onOpen={openView} />}
            {(filters.length > 0 || sorts.length > 0) && (
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
                {filters.map((f) => (
                  <span key={f.col} className="chip on cm-chip">
                    <button type="button" className="linkish" onClick={(e) => setMenu({ col: f.col, anchor: e.currentTarget.getBoundingClientRect() })}>{describe(f, byIndex(f.col).name, typeOf(byIndex(f.col)))}</button>
                    <button type="button" className="linkish" aria-label={`Remove filter ${byIndex(f.col).name}`} onClick={() => apply(f.col, null)}>×</button>
                  </span>
                ))}
                {sorts.map((x, n) => (
                  <span key={`s${x.col}`} className="chip cm-chip">
                    <span>{n ? "then" : "Sorted by"} {byIndex(x.col).name} {x.dir === "asc" ? "↑" : "↓"}</span>
                    <button type="button" className="linkish" aria-label={`Stop sorting by ${byIndex(x.col).name}`} onClick={() => sortColumn(x.col, null, true)}>×</button>
                  </span>
                ))}
                <button className="btn sm" onClick={reset}>Clear all</button>
              </div>
            )}
            {!d.can_reveal && cols.some((c) => c.sensitive) && <div className="small">Emails and phone numbers are shown partly hidden for people who can only view this project, and are not searched.</div>}
          </div>

          <div className={`card sheetview${full ? " full" : ""}`}>
            <div className="row between vtools">
              <strong>{filters.length > 0 || sent ? `${total.toLocaleString()} of ${d.total.toLocaleString()} records` : `${total.toLocaleString()} ${total === 1 ? "record" : "records"}`}{rows.busy && <span className="small"> · loading…</span>}</strong>
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
                {hiddenCount > 0 && <button type="button" className="btn sm" onClick={showAll}>Show {hiddenCount} hidden {hiddenCount === 1 ? "column" : "columns"}</button>}
                <div className="seg" role="group" aria-label="Row spacing">
                  {(["compact", "comfortable"] as const).map((x) => <button key={x} type="button" className={layout.density === x ? "on" : ""} onClick={() => change({ density: x })}>{x === "compact" ? "Compact" : "Comfortable"}</button>)}
                </div>
                <label className="row small" style={{ gap: 6, margin: 0 }}><input type="checkbox" checked={layout.wrap} onChange={(e) => change({ wrap: e.target.checked })} />Wrap text</label>
                <select aria-label="Zoom" value={layout.zoom} onChange={(e) => change({ zoom: Number(e.target.value) })}>
                  {ZOOMS.map((x) => <option key={x} value={x}>{Math.round(x * 100)}%</option>)}
                </select>
                <button type="button" className="btn sm" onClick={() => change({ widths: { ...layout.widths, ...Object.fromEntries(visible.map((c) => [c.name, fitWidth(c.name, c.i, rows)])) } })}>Fit columns</button>
                <button type="button" className="btn sm" onClick={() => change(PLAIN)}>Reset layout</button>
                {wide && <button type="button" className="btn sm" aria-expanded={keys} onClick={() => setKeys(!keys)}>Shortcuts</button>}
                <button type="button" className="btn sm" onClick={() => setFull(!full)}>{full ? "Exit full screen" : "Full screen"}</button>
              </div>
            </div>
            {layout.groups.length > 0 && (
              <div className="row vbar"><span className="small">Column groups:</span>
                {layout.groups.map((g, n) => (
                  <span key={n} className="chip cm-chip">
                    <button type="button" className="linkish" aria-expanded={g.open} onClick={() => change({ groups: layout.groups.map((x, k) => (k === n ? { ...x, open: !x.open } : x)) })}>{g.open ? "−" : "+"} {g.cols[0]} … {g.cols[g.cols.length - 1]} ({g.cols.length})</button>
                    <button type="button" className="linkish" aria-label="Remove group" onClick={() => change({ groups: layout.groups.filter((_, k) => k !== n) })}>×</button>
                  </span>
                ))}
              </div>
            )}
            {keys && <div className="vbar vkeys">{SHORTCUTS.map(([a, b]) => <div key={a} className="small"><strong>{a}</strong> {b}</div>)}</div>}
            {wide && <div className="small selhint">Click or drag to select. Right-click for actions. Double-click or Enter opens a record. Drag a selected column heading to move it.</div>}
            <div className="vbody">
              <Grid cols={gridCols} layout={layout} change={change} rows={rows} sel={sel} wide={wide} full={full} resetKey={query}
                number={(pos, r) => (master ? pos + 1 : r.row)} head={head} cell={cell}
                sorted={(i) => { const by = sorts.find((x) => x.col === i); return by ? (by.dir === "asc" ? "ascending" : "descending") : "none"; }}
                onOpen={openRecord} onMenu={(x, y) => setCtx({ x, y })} onMove={move} onKey={onKey} />
              {openPos !== null && (
                <aside className="vside" aria-label="Record" onKeyDown={(e) => e.key === "Escape" && setOpenPos(null)}>
                  <div className="row between" style={{ gap: 8 }}>
                    <span className="small">{(openPos + 1).toLocaleString()} of {total.toLocaleString()}</span>
                    <div className="row" style={{ gap: 6 }}>
                      <button type="button" className="btn sm" disabled={openPos === 0} onClick={() => step(-1)}>‹ Previous</button>
                      <button type="button" className="btn sm" disabled={openPos + 1 >= total} onClick={() => step(1)}>Next ›</button>
                      <button type="button" className="btn sm" onClick={() => setOpenPos(null)}>Close</button>
                    </div>
                  </div>
                  {!shown ? <Status error="" loading /> : <>
                    <h2 style={{ margin: 0 }}>{title(shown)}</h2>
                    <table className="vfields"><tbody>
                      {cols.filter((c) => shown.cells[c.i] && !(view === "messages" && ["Stage", "Date", "Status", "Message", "Reply"].includes(c.name))).map((c) => <tr key={c.i}><th scope="row">{c.name}{c.group && <div className="small">{c.group}</div>}</th><td><Hl text={shown.cells[c.i]} words={wordsFor(c.i)} /></td></tr>)}
                    </tbody></table>
                    {master && people && (
                      <div className="stack" style={{ gap: 6 }}>
                        <strong>{people.length} {people.length === 1 ? "person" : "people"} at this company</strong>
                        {people.length === 0 && <div className="small">Nobody is known here yet: only the company itself is in the spreadsheets.</div>}
                        {people.map((p) => (
                          <div key={p.id} className="card pad" style={{ padding: "8px 12px" }}>
                            <div>{p.name || p.id}{p.title && <span className="small"> · {p.title}</span>}</div>
                            <div className="small">{p.messages || 0} {Number(p.messages) === 1 ? "message" : "messages"} · {p.replies || 0} {Number(p.replies) === 1 ? "reply" : "replies"}{p.status && ` · ${p.status}`}</div>
                          </div>
                        ))}
                      </div>
                    )}
                    {master && thread && (
                      <div className="stack" style={{ gap: 8 }}>
                        <strong>{view === "messages" ? "Whole conversation: " : ""}{thread.messages.length} {thread.messages.length === 1 ? "message" : "messages"}</strong>
                        {thread.messages.map((m, i) => (
                          <div key={i} className="card pad" style={{ padding: "8px 12px" }}>
                            <div className="small">{[m.stage, m.date || "no date", m.status, m.note && `connection: ${m.note}`, `${m.file} › ${m.tab} #${m.row}`, m.also?.length ? `also in ${m.also.join(", ")}` : ""].filter(Boolean).join(" · ")}</div>
                            <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{m.message || (m.reply ? "" : <span className="small">(no text)</span>)}</div>
                            {m.reply && <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", marginTop: 6, paddingLeft: 10, borderLeft: "3px solid var(--accent)" }}><span className="small">Reply</span><br />{m.reply}</div>}
                          </div>
                        ))}
                        <div className="small">Made from: {thread.sources.map((s) => `${s[0]} › ${s[1]} #${s[2]}`).join(" · ")}</div>
                      </div>
                    )}
                  </>}
                </aside>
              )}
            </div>
            {wide && sel.any && <SelectionBar figures={figures} onCopy={copy} onMore={(x, y) => setCtx({ x, y })} onClear={sel.clear} />}
          </div>
        </>
      )}

      {menu && byIndex(menu.col) && (
        <ColumnMenu key={menu.col} col={{ i: menu.col, name: byIndex(menu.col).name, type: typeOf(byIndex(menu.col)) }} anchor={menu.anchor}
          filter={filters.find((f) => f.col === menu.col)} sorts={sorts} frozen={layout.pins.includes(byIndex(menu.col).name)} canValues={!!d.can_reveal || !byIndex(menu.col).sensitive}
          url={`${base}/values${vq ? `?${vq}` : ""}`} body={{ file_id: master ? null : d.file?.id ?? null, q: sent, filters }}
          onApply={(f) => apply(menu.col, f)} onSort={(dir, add) => sortColumn(menu.col, dir, add)}
          onHide={() => hide([menu.col])} onFreeze={() => pin(menu.col)} onClose={() => setMenu(null)} />
      )}

      {ctx && <ContextMenu x={ctx.x} y={ctx.y} actions={actions()} onClose={() => setCtx(null)} />}

    </div>
  );
}
