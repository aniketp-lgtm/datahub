import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import ColumnMenu from "../ColumnMenu";
import SavedViews, { ViewState } from "../SavedViews";
import { ColType, describe, Filter, Sort } from "../filters";

type Col = { i: number; name: string; group: string; kind: "text" | "choice" | "number" | "date"; type?: ColType; filled: number; sensitive: boolean; activity?: boolean; values?: string[]; min?: number | string; max?: number | string };
export type Info = {
  project: { id: string; name: string }; can_reveal: boolean; sources: { id: string; name: string; note: string }[];
  file: { id: string; name: string } | null; tab: string; others: string[]; activity: { tab: string; rows: number; linked: number; note: string }[]; columns: Col[]; total: number; problems: string[]; master?: any; can_rebuild?: boolean;
};
type Row = { row: number; cells: string[]; hits: number[] };
type Result = { total: number; rows: Row[] };
const PAGE = 50;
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
  const { toast } = useApp();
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
  const [frozen, setFrozen] = useState<number | null>(null);
  const [page, setPage] = useState(0);
  const [hidden, setHidden] = useState<Set<number> | null>(null);
  const [res, setRes] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState<Row | null>(null);
  const dlg = useRef<HTMLDialogElement>(null);

  useEffect(() => { const t = setTimeout(() => { setSent(q); setPage(0); }, 250); return () => clearTimeout(t); }, [q]);
  useEffect(() => { setFilters([]); setSorts([]); setFrozen(null); setMenu(null); setPage(0); setHidden(null); setQ(""); }, [d?.file?.id, view]);
  const body = JSON.stringify({ file_id: master ? null : d?.file?.id ?? null, q: sent, sorts, offset: page * PAGE, limit: PAGE, filters });
  useEffect(() => {
    if (!d?.file) return;
    let live = true;
    setBusy(true);
    api<Result>(`${base}/search${vq ? `?${vq}` : ""}`, { method: "POST", json: JSON.parse(body) })
      .then((r) => live && setRes(r)).catch((e) => toast(e.message)).finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [body, base, vq, d?.file?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (shown) dlg.current?.showModal(); }, [shown]);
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
  }, [shown]); // eslint-disable-line react-hooks/exhaustive-deps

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
  const chosen = hidden ? cols.filter((c) => !hidden.has(c.i)).slice(0, 200)
    : [...firstColumns, ...cols.filter((c) => (filtered.has(c.i) || sorts.some((x) => x.col === c.i)) && !firstColumns.includes(c))];  // a column you filter or sort on is shown, to see why a row matched
  const pinned = cols.find((c) => c.i === frozen);
  const visible = pinned ? [pinned, ...chosen.filter((c) => c.i !== pinned.i)] : chosen;
  const byIndex = (i: number) => cols.find((c) => c.i === i)!;
  const typeOf = (c: Col): ColType => c.type ?? (c.kind === "number" || c.kind === "date" ? c.kind : "text");
  const words = sent.split(/\s+/).filter(Boolean);
  const wordsFor = (i: number) => {
    const f = filters.find((x) => x.col === i);
    const extra = f?.op === "cond" ? f.conds.filter((c) => c.op === "contains" && typeOf(byIndex(i)) === "text").map((c) => c.a.trim()).filter(Boolean) : [];
    return extra.length ? [...words, ...extra] : words;
  };
  const apply = (col: number, f: Filter | null) => { setFilters((all) => [...all.filter((x) => x.col !== col), ...(f ? [f] : [])]); setPage(0); };
  const sortColumn = (col: number, dir: "asc" | "desc" | null, add: boolean) => {
    setSorts((all) => {
      const next = dir ? { col, dir } : null;
      if (!add) return next ? [next] : all.filter((x) => x.col !== col);
      return [...all.filter((x) => x.col !== col), ...(next ? [next] : [])].slice(-5);
    });
    setPage(0);
  };
  const hide = (i: number) => {
    setHidden(new Set(cols.filter((c) => c.i === i || !visible.some((v) => v.i === c.i)).map((c) => c.i)));
    if (frozen === i) setFrozen(null);
  };
  // saved views keep columns by name, so they still fit after the sheet changes
  const state = (): ViewState => ({
    q, frozen: pinned?.name ?? null, columns: hidden ? visible.map((c) => c.name) : null,
    filters: filters.map((f) => ({ ...f, col: byIndex(f.col).name })), sorts: sorts.map((x) => ({ col: byIndex(x.col).name, dir: x.dir })),
  });
  const openView = (v: ViewState) => {
    const at = (name: string) => cols.find((c) => c.name === name && (d.can_reveal || !c.sensitive))?.i;
    const known = <T extends { col: string }>(list: T[]) => list.flatMap((x) => (at(x.col) === undefined ? [] : [{ ...x, col: at(x.col)! }]));
    setFilters(known(v.filters ?? []) as Filter[]);
    setSorts(known(v.sorts ?? []) as Sort[]);
    setFrozen(v.frozen ? at(v.frozen) ?? null : null);
    setHidden(v.columns ? new Set(cols.filter((c) => !v.columns!.includes(c.name)).map((c) => c.i)) : null);
    setQ(v.q ?? ""); setSent(v.q ?? ""); setPage(0);
  };
  const reset = () => { setFilters([]); setSorts([]); setPage(0); };
  const total = res?.total ?? 0;
  const title = (r: Row) => {  // a record is headed by who or what it is about
    if (!master) return `Row ${r.row}`;
    const at = (name: string) => r.cells[cols.findIndex((c) => c.name === name)] || "";
    const by = view === "messages" ? at("Person") : view === "people" ? at("ID") : at("Company");
    return by || at("ID") || `Row ${r.row}`;
  };
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const groups = visible.some((c) => c.group) ? visible.reduce<{ name: string; n: number }[]>((acc, c) => { const last = acc[acc.length - 1]; if (last && last.name === c.group) last.n++; else acc.push({ name: c.group, n: 1 }); return acc; }, []) : [];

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
                      <input type="checkbox" checked={visible.some((v) => v.i === c.i)} onChange={(e) => { const now = new Set(hidden ?? cols.filter((x) => !visible.some((v) => v.i === x.i)).map((x) => x.i)); if (e.target.checked) now.delete(c.i); else now.add(c.i); setHidden(now); }} />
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

          <div className="card" style={{ overflow: "hidden", opacity: busy ? 0.7 : 1 }}>
            <div className="row between pad" style={{ padding: "10px 14px" }}>
              <strong>{filters.length > 0 || sent ? `${total.toLocaleString()} of ${d.total.toLocaleString()} records` : `${total.toLocaleString()} ${total === 1 ? "record" : "records"}`}</strong>
              <div className="row">
                <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="small">Page {page + 1} of {pages}</span>
                <button className="btn sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            </div>
            <div className="scroll"><table className={pinned ? "frozen" : undefined}>
              <thead>
                {groups.length > 0 && !pinned && <tr><th />{groups.map((g, i) => <th key={i} colSpan={g.n} className="small" style={{ textAlign: "left" }}>{g.name}</th>)}</tr>}
                <tr><th>Row</th>{visible.map((c) => {
                  const by = sorts.find((x) => x.col === c.i);
                  const on = filtered.has(c.i);
                  const usable = d.can_reveal || !c.sensitive;
                  return (
                    <th key={c.i} scope="col" aria-sort={by ? (by.dir === "asc" ? "ascending" : "descending") : "none"}>
                      <button type="button" className={`cm-head${on ? " on" : ""}`} disabled={!usable} aria-label={`${c.name}: sort and filter${on ? " (filtered)" : ""}`} onClick={(e) => setMenu({ col: c.i, anchor: e.currentTarget.getBoundingClientRect() })}>
                        <span>{c.name}</span>{by && <span aria-hidden>{by.dir === "asc" ? "↑" : "↓"}</span>}
                        {usable && (on ? <svg aria-hidden viewBox="0 0 16 16" width="13" height="13"><path d="M2 3h12L9.500 8.500V13l-3-1.500v-3z" fill="currentColor" /></svg> : <span aria-hidden className="cm-caret">▾</span>)}
                      </button>
                    </th>);
                })}</tr>
              </thead>
              <tbody>
                {(res?.rows ?? []).map((r) => (
                  <tr key={r.row} onClick={() => setShown(r)} style={{ cursor: "pointer" }}>
                    <td className="small num">{r.row}</td>
                    {visible.map((c, n) => {
                      const elsewhere = n === 0 ? r.hits.filter((h) => !visible.some((v) => v.i === h)) : [];
                      return (
                        <td key={c.i} style={{ maxWidth: 280, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={r.cells[c.i]}>
                          {r.cells[c.i] ? <Hl text={r.cells[c.i]} words={wordsFor(c.i)} /> : <span className="small">—</span>}
                          {elsewhere.length > 0 && <div className="small">also found in: {elsewhere.map((h) => byIndex(h).name).join(", ")}</div>}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                {res && res.rows.length === 0 && <tr><td colSpan={visible.length + 1} className="empty">No record matches. Try fewer words or remove a filter.</td></tr>}
              </tbody>
            </table></div>
          </div>
        </>
      )}

      {menu && byIndex(menu.col) && (
        <ColumnMenu key={menu.col} col={{ i: menu.col, name: byIndex(menu.col).name, type: typeOf(byIndex(menu.col)) }} anchor={menu.anchor}
          filter={filters.find((f) => f.col === menu.col)} sorts={sorts} frozen={frozen === menu.col} canValues={!!d.can_reveal || !byIndex(menu.col).sensitive}
          url={`${base}/values${vq ? `?${vq}` : ""}`} body={{ file_id: master ? null : d.file?.id ?? null, q: sent, filters }}
          onApply={(f) => apply(menu.col, f)} onSort={(dir, add) => sortColumn(menu.col, dir, add)}
          onHide={() => hide(menu.col)} onFreeze={() => setFrozen(frozen === menu.col ? null : menu.col)} onClose={() => setMenu(null)} />
      )}

      <dialog ref={dlg} className="dlg" style={{ width: "min(560px, calc(100vw - 32px))" }} onClose={() => setShown(null)}>
        {shown && (
          <form method="dialog">
            <div className="row between"><h2 style={{ margin: 0 }}>{title(shown)}</h2><button className="btn sm" value="close">Close</button></div>
            <div className="scroll" style={{ maxHeight: "60vh" }}>
              <table><tbody>
                {cols.filter((c) => shown.cells[c.i] && !(view === "messages" && ["Stage", "Date", "Status", "Message", "Reply"].includes(c.name))).map((c) => <tr key={c.i}><th scope="row" style={{ width: "40%" }}>{c.name}{c.group && <div className="small">{c.group}</div>}</th><td style={{ wordBreak: "break-word" }}><Hl text={shown.cells[c.i]} words={wordsFor(c.i)} /></td></tr>)}
              </tbody></table>
              {master && people && (
                <div className="stack" style={{ gap: 6, marginTop: 14 }}>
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
                <div className="stack" style={{ gap: 8, marginTop: 14 }}>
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
            </div>
          </form>
        )}
      </dialog>
    </div>
  );
}
