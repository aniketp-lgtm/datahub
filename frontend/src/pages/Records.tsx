import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import ColumnMenu from "../ColumnMenu";
import Comments from "../Comments";
import useHere from "../useHere";
import SavedViews, { View, ViewState } from "../SavedViews";
import { ColType, describe, describeGroups, Filter, Group, Highlight, Sort } from "../filters";
import HighlightRules from "../HighlightRules";
import Insights from "../Insights";
import FilterBuilder from "../FilterBuilder";
import FindBar from "../FindBar";
import SearchBar, { Search, searched } from "../SearchBar";
import { Action, ContextMenu, copySelection, request, SelectionBar, useFigures, useSelection } from "../Selection";
import Grid, { fitWidth, GridCol, MAX_TOP, PLAIN, Row, useLayout, useRows } from "../Grid";

type Col = { i: number; name: string; group: string; kind: "text" | "choice" | "number" | "date"; type?: ColType; filled: number; sensitive: boolean; activity?: boolean; values?: string[]; min?: number | string; max?: number | string };
export type Info = {
  project: { id: string; name: string }; can_reveal: boolean; sources: { id: string; name: string; note: string }[];
  file: { id: string; name: string } | null; stamp?: string; tab: string; others: string[]; activity: { tab: string; rows: number; linked: number; note: string }[]; columns: Col[]; total: number; problems: string[]; master?: any; can_rebuild?: boolean;
};
const WIDE = window.matchMedia("(min-width:701px)");  // selecting is for computers; on a phone a tap opens the record
const ZOOMS = [0.75, 0.9, 1, 1.1, 1.25, 1.5];
const NO_SEARCH: Search = { q: "", match: "all", exclude: "", inCols: [], messages: true };
const SHORTCUTS: [string, string][] = [["Move", "Arrow keys, Page Up / Down, Home / End"], ["Jump to the edge", "Ctrl or ⌘ + arrows, Home, End"],
  ["Extend the selection", "Shift + any of the above, or Shift + click"], ["Add to the selection", "Ctrl or ⌘ + click"], ["Select column / row", "Ctrl + Space / Shift + Space"],
  ["Select everything", "Ctrl or ⌘ + A"], ["Find in table", "Ctrl or ⌘ + F, then Enter / Shift + Enter"], ["Copy inside DataHub", "Ctrl or ⌘ + C"], ["Open the record", "Enter"], ["Hide selected columns", "Ctrl or ⌘ + Alt + 0"],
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
export function RecordsPanel({ projectId, projects = "", mode, view = "people", refresh = 0, onLoaded, asked = null, onAsked }: { projectId: string; projects?: string; mode: "records" | "master"; view?: MasterView; refresh?: number; onLoaded?: (d: Info) => void; asked?: { q: string; filters: any[]; groups: any[] } | null; onAsked?: () => void }) {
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
  const [search, setSearch] = useState<Search>(NO_SEARCH);
  const [sent, setSent] = useState<Search>(NO_SEARCH);    // the search as last sent: a moment after the typing stops
  const [groups, setGroups] = useState<Group[]>([]);
  const [groupsJoin, setGroupsJoin] = useState<"and" | "or">("and");
  const [building, setBuilding] = useState(false);
  const [finding, setFinding] = useState(false);
  const [findText, setFindText] = useState("");
  const [highlights, setHighlights] = useState<Highlight[]>([]);
  const [painting, setPainting] = useState(false);
  const [groupBy, setGroupBy] = useState<number | null>(null);
  const [collapsed, setCollapsed] = useState<string[]>([]);
  const [insight, setInsight] = useState<number | null>(null);   // the column summaries and charts are open on
  const [filters, setFilters] = useState<Filter[]>([]);
  const [menu, setMenu] = useState<{ col: number; anchor: DOMRect | null } | null>(null);
  const [sorts, setSorts] = useState<Sort[]>([]);
  const [layout, change] = useLayout(`dh-grid:${me.id}:${mode}:${projects || projectId}:${master ? view : fileId}`);
  const [openPos, setOpenPos] = useState<number | null>(null);   // the record in the side panel, by its place in the list
  const [shown, setShown] = useState<Row | null>(null);
  const [full, setFull] = useState(false);
  const [keys, setKeys] = useState(false);

  useEffect(() => { const t = setTimeout(() => setSent(search), 250); return () => clearTimeout(t); }, [search]);
  useEffect(() => { setFilters([]); setSorts([]); setMenu(null); setSearch(NO_SEARCH); setSent(NO_SEARCH); setGroups([]); setFinding(false); setFindText(""); setHighlights([]); setGroupBy(null); setCollapsed([]); setInsight(null); }, [d?.file?.id, view]);
  useEffect(() => {   // the Ask box's filters replace the table's, once its columns are known (and after the reset above)
    if (!asked || !d?.file) return;
    const at = (name: string) => d.columns.find((c) => c.name === name)?.i;
    const known = (list: any[]) => list.flatMap((x) => (at(x.col) === undefined ? [] : [{ ...x, col: at(x.col)! }]));
    setFilters(known(asked.filters) as Filter[]);
    setGroups(asked.groups.map((g) => ({ join: g.join, rules: known(g.rules) })) as Group[]);
    setGroupsJoin("and"); setSorts([]); setGroupBy(null); setCollapsed([]); setFinding(false); setFindText("");
    const next = { ...NO_SEARCH, q: asked.q };
    setSearch(next); setSent(next);
    onAsked?.();
  }, [asked, d?.file?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {   // the browser's own find cannot see rows that are not drawn, so this one takes its place
    const press = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "f") { e.preventDefault(); setFinding(true); document.querySelector<HTMLInputElement>('[aria-label="Find in table"]')?.select(); } };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, []);
  const query = d?.file ? JSON.stringify({ file_id: master ? null : d.file.id, q: sent.q, match: sent.match, exclude: sent.exclude, in_cols: sent.inCols,
    messages: master && sent.messages, sorts, filters, groups, groups_join: groupsJoin, group_by: groupBy, collapsed }) : "";
  // highlight rules colour the rows without changing which are listed, so they do not clear the selection
  const painted = query && highlights.length ? JSON.stringify({ ...JSON.parse(query), highlights }) : query;
  // the master sheet as last seen: when it is rebuilt or commented on, the rows are asked for again in place
  const here = useHere(master ? projects || projectId : "", refresh);
  const [seen, setSeen] = useState({ comments: "", mine: 0 });
  const [applied, setApplied] = useState(0);
  const rows = useRows(`${base}/search${vq ? `?${vq}` : ""}`, painted, toast, `${d?.stamp ?? ""}|${seen.comments}|${seen.mine}`);

  // saved views and the person's own highlight rules, kept by DataHub
  const tableProjects = projects || d?.project.id || "";
  const viewScope = master ? view : "records";
  const savedFor = `${tableProjects}|${viewScope}`;   // an answer for another table is never taken for this one
  const saved = useLoad<{ for: string; views: View[]; own: { highlights?: any[] } }>(async () => (tableProjects
    ? { ...(await api<{ views: View[]; own: {} }>(`/views?projects=${tableProjects}&scope=${viewScope}`)), for: savedFor }
    : { for: "", views: [], own: {} }), [tableProjects, viewScope]);
  useEffect(() => { setOpenPos(null); }, [query]);
  useEffect(() => {
    if (openPos === null) { setShown(null); return; }
    const r = rows.get(openPos);
    if (r) setShown(r); else rows.ensure(openPos, openPos);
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
  }, [shown?.row, base, d?.stamp]); // eslint-disable-line react-hooks/exhaustive-deps

  const [wide, setWide] = useState(WIDE.matches);
  useEffect(() => { const f = () => setWide(WIDE.matches); WIDE.addEventListener("change", f); return () => WIDE.removeEventListener("change", f); }, []);
  const [ctx, setCtx] = useState<{ x: number; y: number } | null>(null);
  const shownIds = useRef<number[]>([]);   // the columns on screen, worked out below
  const [ids, setIds] = useState<number[]>([]);
  useEffect(() => { if (shownIds.current.join() !== ids.join()) setIds(shownIds.current); });
  const sel = useSelection(ids, rows.total, query, `${base}|${vq}|${d?.file?.id ?? ""}|${ids.join()}`);
  const scope = query ? JSON.parse(query) : {};
  const selectUrl = `${base}/select${vq ? `?${vq}` : ""}`;
  const selected = wide && sel.any ? { ...scope, ...request(sel.picked, ids) } : null;
  const figures = useFigures(selectUrl, sel.dragging ? null : selected);
  const copy = () => {
    if (!selected) return;
    copySelection(selectUrl, selected).catch((e) => toast(e.message || "Could not copy"));
  };

  useEffect(() => { if (openPos !== null && sel.active) setOpenPos(sel.active.r); }, [sel.active?.r]); // eslint-disable-line react-hooks/exhaustive-deps

  const ownLoaded = useRef("");
  useEffect(() => {   // the person's own highlight rules come back with the table
    const key = `${tableProjects}|${viewScope}|${d?.file?.id}`;
    if (saved.data?.for !== savedFor || !d?.columns.length || ownLoaded.current === key) return;
    ownLoaded.current = key;
    setHighlights((saved.data.own.highlights ?? []).flatMap((h: any) => { const c = d.columns.find((x) => x.name === h.col); return c ? [{ ...h, col: c.i }] : []; }));
  }, [saved.data, d?.columns]); // eslint-disable-line react-hooks/exhaustive-deps

  const top = useRef(0);
  const [jump, setJump] = useState<{ pos: number; n: number } | null>(null);
  const [rebuilt, setRebuilt] = useState("");
  const kept = useRef<{ from: string; state: ViewState; ref?: Row["ref"]; gap: number; open: boolean; col: number | null; applied: number } | null>(null);
  useEffect(() => { if (refresh) info.reload(); }, [refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!here) return;
    if (here.stamp && d?.stamp && here.stamp !== d.stamp && d.columns.length && !kept.current) {
      const pos = openPos ?? sel.active?.r ?? top.current;
      const r = rows.get(pos);
      // remember the place by column names and by who the record is: positions and numbers may all change
      kept.current = { from: d.stamp, state: state(), ref: r?.ref, gap: Math.max(0, pos - top.current), open: openPos !== null, col: sel.active?.c ?? null, applied: 0 };
      info.reload();
    }
    setSeen((s) => (s.comments === here.comments ? s : { ...s, comments: here.comments }));
  }, [here]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {   // the new sheet is described: put the view back on its columns
    const p = kept.current;
    if (!p || p.applied || !d?.stamp || d.stamp === p.from) return;
    p.applied = applied + 1;
    setApplied(p.applied);    // the record is looked for in a later pass, once the view is on the new columns
    openView(p.state);
    setOpenPos(null);
    setShown(null);
  }, [d]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {   // and, once the rows are in, find the record again
    const p = kept.current;
    if (!p || p.applied !== applied || !applied || !rows.ready || rows.busy || sent.q !== p.state.q) return;
    kept.current = null;
    const done = (found: boolean) => setRebuilt(found ? "The master sheet was rebuilt. Your search, filters and place were kept."
      : "The master sheet was rebuilt. Your search and filters were kept; the record you were on is no longer listed.");
    if (!p.ref) { done(true); return; }
    api<{ pos: number }>(`/master-locate?projects=${projects || projectId}&view=${view}`, { method: "POST", json: { ...JSON.parse(query), ref: p.ref } }).then(({ pos }) => {
      done(pos >= 0);
      if (pos < 0) return;
      setJump((j) => ({ pos: Math.max(0, pos - p.gap), n: (j?.n ?? 0) + 1 }));
      setTimeout(() => { if (p.col !== null && wide) sel.goto({ r: pos, c: p.col }); if (p.open) setOpenPos(pos); }, 300);
    }).catch(() => done(true));
  });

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
  const usableCols = cols.filter((c) => d.can_reveal || !c.sensitive);
  const wanted = searched(sent, usableCols.filter((c) => !c.activity));
  const words = [...wanted.any, ...(findText ? [findText] : [])];
  const wordsFor = (i: number) => {
    const words_ = [...words, ...(wanted.by.get(i) ?? [])];
    const f = filters.find((x) => x.col === i);
    const extra = f?.op === "cond" ? f.conds.filter((c) => c.op === "contains" && typeOf(byIndex(i)) === "text").map((c) => c.a.trim()).filter(Boolean) : [];
    return extra.length ? [...words_, ...extra] : words_;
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
  const change_ = (c: Partial<Search>) => setSearch((s) => ({ ...s, ...c }));
  const state = (): ViewState => ({
    q: search.q, match: search.match, exclude: search.exclude, inCols: search.inCols.map((i) => byIndex(i).name), messages: search.messages,
    frozen: layout.pins[layout.pins.length - 1] ?? null, pins: layout.pins, top: layout.top, columns: layout.shown || layout.order.length ? ordered.map((c) => c.name) : null,
    filters: filters.map((f) => ({ ...f, col: byIndex(f.col).name })), sorts: sorts.map((x) => ({ col: byIndex(x.col).name, dir: x.dir })),
    groups: groups.map((g) => ({ ...g, rules: g.rules.map((r) => ({ ...r, col: byIndex(r.col).name })) })), groupsJoin,
    highlights: rulesByName(highlights), groupBy: groupBy === null ? null : byIndex(groupBy).name, collapsed,
  });
  const openView = (v: ViewState) => {
    const at = (name: string) => usableCols.find((c) => c.name === name)?.i;
    const known = <T extends { col: string }>(list: T[]) => list.flatMap((x) => (at(x.col) === undefined ? [] : [{ ...x, col: at(x.col)! }]));
    setFilters(known(v.filters ?? []) as Filter[]);
    setSorts(known(v.sorts ?? []) as Sort[]);
    setGroups((v.groups ?? []).map((g) => ({ join: g.join, rules: known(g.rules) })).filter((g) => g.rules.length) as Group[]);
    setGroupsJoin(v.groupsJoin ?? "and");
    setHighlights(known((v.highlights ?? []) as any[]) as unknown as Highlight[]);
    setGroupBy(v.groupBy ? at(v.groupBy) ?? null : null);
    setCollapsed(v.collapsed ?? []);
    change({ shown: v.columns ?? null, order: v.columns ?? [], pins: v.pins ?? (v.frozen ? [v.frozen] : []), top: v.top ?? 0 });
    const next = { q: v.q ?? "", match: v.match ?? "all", exclude: v.exclude ?? "", inCols: (v.inCols ?? []).flatMap((n) => at(n) ?? []), messages: v.messages ?? true };
    setSearch(next); setSent(next);
  };
  const clearSearch = () => { setSearch((s) => ({ ...NO_SEARCH, messages: s.messages })); setSent((s) => ({ ...NO_SEARCH, messages: s.messages })); };
  const rulesByName = (list: Highlight[]) => list.map((h) => ({ ...h, col: byIndex(h.col).name }));
  const paintWith = (list: Highlight[]) => {
    setHighlights(list);
    api(`/views?projects=${tableProjects}`, { method: "PUT", json: { scope: viewScope, name: "", state: { highlights: rulesByName(list) } } })
      .then(() => saved.reload()).catch((e) => toast(e.message));
  };
  const reset = () => { setFilters([]); setGroupBy(null); setCollapsed([]); setSorts([]); setGroups([]); clearSearch(); };
  const searching = !!(search.q || search.exclude || search.inCols.length || search.match !== "all");

  // one-click filters, offered when the table has the column
  const named = (...names_: string[]) => names_.map((n) => usableCols.concat(cols).find((c) => c.name === n)).find(Boolean);
  const presets = ([
    ["Has email", named("Email"), "filled"], ["Has phone", named("Phone"), "filled"], ["Has LinkedIn", named("LinkedIn (person)", "LinkedIn (company)"), "filled"],
    ["Has replied", named("Replies", "Replied"), "replied"], ["No message yet", named("Messages"), "silent"],
  ] as const).flatMap(([label, col, kind]) => {
    if (!col) return [];
    const f: Filter = kind === "filled" ? { col: col.i, op: "cond", join: "and", conds: [{ op: "filled", a: "", b: "" }] }
      : { col: col.i, op: kind === "replied" ? "not_in" : "in", values: ["0", ""] };
    const on = JSON.stringify(filters.find((x) => x.col === col.i)) === JSON.stringify(f);
    return [{ label, on, run: () => apply(col.i, on ? null : f) }];
  });
  const pickers = ([["Latest status", named("Latest status", "Engagement")], ["Completeness", named("Completeness %")], ["From project", projects ? named("From project") : undefined], ["Last message date", named("Latest message date")]] as const)
    .flatMap(([label, col]) => (col && (d.can_reveal || !col.sensitive) ? [{ label, col: col.i }] : []));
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
      list.push({ label: `Summarise ${byIndex(selectedCols[0]).name}`, run: () => setInsight(selectedCols[0]) });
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
      {firstCol && r.said && <span className="small" title={r.said}> · message: <Hl text={r.said} words={words} /></span>}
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
              <SearchBar user={me.id} search={search} change={change_} cols={usableCols.filter((c) => !c.activity)} hasMessages={master && (view === "people" || view === "companies") && !!d.master?.messages}
                valuesUrl={`${base}/values${vq ? `?${vq}` : ""}`} fileId={master ? null : d.file.id} />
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
              <button type="button" className="btn" onClick={() => setBuilding(true)}>AND / OR filters</button>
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
            <SavedViews projects={tableProjects} scope={viewScope} views={saved.data?.views ?? []} reload={saved.reload} current={state} onOpen={openView} />
            {(presets.length > 0 || pickers.length > 0) && (
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }} role="group" aria-label="Quick filters">
                <span className="small">Quick filters:</span>
                {presets.map((x) => <button key={x.label} type="button" className={`chip${x.on ? " on" : ""}`} aria-pressed={x.on} onClick={x.run}>{x.label}</button>)}
                {pickers.map((x) => <button key={x.label} type="button" className={`chip${filtered.has(x.col) ? " on" : ""}`} onClick={(e) => setMenu({ col: x.col, anchor: e.currentTarget.getBoundingClientRect() })}>{x.label} ▾</button>)}
              </div>
            )}
            {(filters.length > 0 || sorts.length > 0 || groups.length > 0 || groupBy !== null || searching) && (
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
                {([["Search", search.q, () => change_({ q: "" })], ["Without", search.exclude, () => change_({ exclude: "" })],
                  ["Only in", search.inCols.map((i) => byIndex(i).name).join(", "), () => change_({ inCols: [] })],
                  ["Match", search.match === "any" ? "any word" : search.match === "phrase" ? "exact phrase" : "", () => change_({ match: "all" })]] as const)
                  .filter((x) => x[1]).map(([label, text, remove]) => (
                    <span key={label} className="chip on cm-chip"><span>{label}: {text}</span><button type="button" className="linkish" aria-label={`Remove ${label}`} onClick={remove}>×</button></span>
                  ))}
                {groupBy !== null && (
                  <span className="chip on cm-chip"><span>Grouped by {byIndex(groupBy).name}</span><button type="button" className="linkish" aria-label="Stop grouping" onClick={() => { setGroupBy(null); setCollapsed([]); }}>×</button></span>
                )}
                {groups.length > 0 && (
                  <span className="chip on cm-chip">
                    <button type="button" className="linkish" onClick={() => setBuilding(true)}>{describeGroups(groups, groupsJoin, (i) => ({ name: byIndex(i).name, type: typeOf(byIndex(i)) }))}</button>
                    <button type="button" className="linkish" aria-label="Remove conditions" onClick={() => setGroups([])}>×</button>
                  </span>
                )}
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

          {rebuilt && <div className="banner row between" role="status"><span>{rebuilt}</span><button type="button" className="linkish" onClick={() => setRebuilt("")}>Dismiss</button></div>}
          <div className={`card sheetview${full ? " full" : ""}`}>
            <div className="row between vtools">
              <strong>{filters.length > 0 || groups.length > 0 || sent.q || sent.exclude ? `${total.toLocaleString()} of ${d.total.toLocaleString()} records` : `${total.toLocaleString()} ${total === 1 ? "record" : "records"}`}{rows.busy && <span className="small"> · loading…</span>}</strong>
              {!!here?.people.length && <span className="small viewers" title={here.people.join(", ")}>Also viewing: {here.people.slice(0, 3).join(", ")}{here.people.length > 3 && ` +${here.people.length - 3}`}</span>}
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
                {hiddenCount > 0 && <button type="button" className="btn sm" onClick={showAll}>Show {hiddenCount} hidden {hiddenCount === 1 ? "column" : "columns"}</button>}
                <div className="seg" role="group" aria-label="Row spacing">
                  {(["compact", "comfortable"] as const).map((x) => <button key={x} type="button" className={layout.density === x ? "on" : ""} onClick={() => change({ density: x })}>{x === "compact" ? "Compact" : "Comfortable"}</button>)}
                </div>
                <button type="button" className="btn sm" onClick={() => setFinding(true)}>Find</button>
                <select aria-label="Group by" value={groupBy ?? ""} onChange={(e) => { setGroupBy(e.target.value === "" ? null : Number(e.target.value)); setCollapsed([]); }}>
                  <option value="">Group by…</option>
                  {usableCols.map((c) => <option key={c.i} value={c.i}>Group by {c.name}</option>)}
                </select>
                <button type="button" className="btn sm" onClick={() => setPainting(true)}>Highlight{highlights.length ? ` (${highlights.length})` : ""}</button>
                <button type="button" className="btn sm" aria-expanded={insight !== null} onClick={() => setInsight(insight === null ? (activeCol ?? visible[0]).i : null)}>Summaries and charts</button>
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
            {finding && <FindBar url={`${base}/find${vq ? `?${vq}` : ""}`} query={query} cols={ids} onText={setFindText}
              go={(r, c) => { sel.goto({ r, c }); setTimeout(() => document.querySelector("table.vgrid td.act")?.scrollIntoView({ block: "center", inline: "nearest" }), 80); }} onClose={() => { setFinding(false); setFindText(""); }} />}
            {keys && <div className="vbar vkeys">{SHORTCUTS.map(([a, b]) => <div key={a} className="small"><strong>{a}</strong> {b}</div>)}</div>}
            {wide && <div className="small selhint">Click or drag to select. Right-click for actions. Double-click or Enter opens a record. Drag a selected column heading to move it.</div>}
            {insight !== null && <Insights url={(what) => `${base}/${what}${vq ? `?${vq}` : ""}`} scope={query} column={insight} setColumn={setInsight}
              cols={cols.map((c) => ({ i: c.i, name: c.name, hidden: !d.can_reveal && c.sensitive }))} onClose={() => setInsight(null)}
              onOnly={(col, value) => apply(col, { col, op: "in", values: [value] })} />}
            <div className="vbody">
              <Grid cols={gridCols} layout={layout} change={change} rows={rows} sel={sel} wide={wide} full={full} resetKey={query.replace(/,"collapsed":\[.*?\](?=\}$)/, "")}
                number={(pos, r) => (master ? pos + 1 : r.row)} head={head} cell={cell}
                sorted={(i) => { const by = sorts.find((x) => x.col === i); return by ? (by.dir === "asc" ? "ascending" : "descending") : "none"; }}
                onOpen={openRecord} onMenu={(x, y) => setCtx({ x, y })} onMove={move} onKey={onKey}
                top={top} jump={jump} onGroup={(v) => setCollapsed((c) => (c.includes(v) ? c.filter((x) => x !== v) : [...c, v]))} />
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
                    {master && d.stamp && <Comments projects={projects || projectId} view={view} row={shown.row} built={d.stamp} version={here?.comments ?? ""}
                      onChange={() => setSeen((s) => ({ ...s, mine: s.mine + 1 }))} />}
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
                          <div key={i} className={`card pad${words.some((w) => `${m.message} ${m.reply ?? ""} ${m.note ?? ""}`.toLowerCase().includes(w.toLowerCase())) ? " matched" : ""}`} style={{ padding: "8px 12px" }}>
                            <div className="small">{[m.stage, m.date || "no date", m.status, m.note && `connection: ${m.note}`, `${m.file} › ${m.tab} #${m.row}`, m.also?.length ? `also in ${m.also.join(", ")}` : ""].filter(Boolean).join(" · ")}</div>
                            <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{m.message ? <Hl text={m.message} words={words} /> : m.reply ? "" : <span className="small">(no text)</span>}</div>
                            {m.reply && <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", marginTop: 6, paddingLeft: 10, borderLeft: "3px solid var(--accent)" }}><span className="small">Reply</span><br /><Hl text={m.reply} words={words} /></div>}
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
          url={`${base}/values${vq ? `?${vq}` : ""}`} body={scope}
          onApply={(f) => apply(menu.col, f)} onSort={(dir, add) => sortColumn(menu.col, dir, add)}
          onHide={() => hide([menu.col])} onFreeze={() => pin(menu.col)} onClose={() => setMenu(null)} />
      )}

      {building && <FilterBuilder cols={cols.map((c) => ({ i: c.i, name: c.name, type: typeOf(c), presenceOnly: !d.can_reveal && c.sensitive }))}
        groups={groups} join={groupsJoin} onApply={(g, j) => { setGroups(g); setGroupsJoin(j); }} onClose={() => setBuilding(false)} />}

      {painting && <HighlightRules cols={cols.map((c) => ({ i: c.i, name: c.name, type: typeOf(c), presenceOnly: !d.can_reveal && c.sensitive }))}
        rules={highlights} onApply={paintWith} onClose={() => setPainting(false)} />}

      {ctx && <ContextMenu x={ctx.x} y={ctx.y} actions={actions()} onClose={() => setCtx(null)} />}

    </div>
  );
}
