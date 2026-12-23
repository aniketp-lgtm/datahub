import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Col = { i: number; name: string; group: string; kind: "text" | "choice" | "number" | "date"; filled: number; sensitive: boolean; activity?: boolean; values?: string[]; min?: number | string; max?: number | string };
export type Info = {
  project: { id: string; name: string }; can_reveal: boolean; sources: { id: string; name: string; note: string }[];
  file: { id: string; name: string } | null; tab: string; others: string[]; activity: { tab: string; rows: number; linked: number; note: string }[]; columns: Col[]; total: number; problems: string[]; master?: any; can_rebuild?: boolean;
};
type Filter = { col: number; op: "in" | "range" | "contains" | "dates"; values: string[]; min: number | null; max: number | null; text: string; after: string; before: string };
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

function FilterEditor({ col, value, onChange, onDone }: { col: Col; value: Filter; onChange: (f: Filter) => void; onDone: () => void }) {
  return (
    <div className="card pad stack" style={{ gap: 8, minWidth: 240, maxWidth: 340, position: "absolute", zIndex: 5, boxShadow: "var(--shadow-pop)" }}>
      <strong>{col.name}</strong>
      {col.kind === "choice" && (
        <div className="stack" style={{ gap: 4, maxHeight: 220, overflow: "auto" }}>
          {(col.values ?? []).map((v) => (
            <label key={v} className="row" style={{ gap: 8 }}>
              <input type="checkbox" checked={value.values.includes(v)} onChange={(e) => onChange({ ...value, values: e.target.checked ? [...value.values, v] : value.values.filter((x) => x !== v) })} />
              {v}
            </label>
          ))}
        </div>
      )}
      {col.kind === "number" && (
        <div className="row">
          <input type="number" aria-label="From" placeholder={`from ${col.min}`} value={value.min ?? ""} onChange={(e) => onChange({ ...value, min: e.target.value === "" ? null : Number(e.target.value) })} />
          <input type="number" aria-label="To" placeholder={`to ${col.max}`} value={value.max ?? ""} onChange={(e) => onChange({ ...value, max: e.target.value === "" ? null : Number(e.target.value) })} />
        </div>
      )}
      {col.kind === "date" && (
        <div className="stack" style={{ gap: 6 }}>
          <label className="small">From<input type="date" min={String(col.min)} max={String(col.max)} value={value.after} onChange={(e) => onChange({ ...value, after: e.target.value })} /></label>
          <label className="small">To<input type="date" min={String(col.min)} max={String(col.max)} value={value.before} onChange={(e) => onChange({ ...value, before: e.target.value })} /></label>
        </div>
      )}
      {col.kind === "text" && <input type="text" autoFocus aria-label="Contains" placeholder="contains…" value={value.text} onChange={(e) => onChange({ ...value, text: e.target.value })} onKeyDown={(e) => e.key === "Enter" && onDone()} />}
      <div><button className="btn sm" onClick={onDone}>Done</button></div>
    </div>
  );
}

const active = (f: Filter) => (f.op === "in" ? f.values.length > 0 : f.op === "range" ? f.min !== null || f.max !== null : f.op === "dates" ? f.after !== "" || f.before !== "" : f.text.trim() !== "");
const describe = (f: Filter, c: Col) => (f.op === "in" ? `${c.name}: ${f.values.join(", ")}` : f.op === "range" ? `${c.name}: ${f.min ?? "…"} to ${f.max ?? "…"}` : f.op === "dates" ? `${c.name}: ${f.after || "…"} to ${f.before || "…"}` : `${c.name} contains “${f.text}”`);

type Thread = { messages: { stage?: string; date: string; status: string; message: string; reply?: string; note?: string; also?: string[]; file: string; tab: string; row: number }[]; sources: [string, string, number][] };

export default function Records() {
  const { projectId } = useParams();
  return <RecordsPanel projectId={projectId!} mode="records" />;
}

/** The searchable table. `mode` "master" shows the project's master sheet (merged, view-only) instead of one of its spreadsheets. */
export function RecordsPanel({ projectId, mode, view = "people", onLoaded }: { projectId: string; mode: "records" | "master"; view?: "people" | "companies"; onLoaded?: (d: Info) => void }) {
  const { toast } = useApp();
  const master = mode === "master";
  const base = `/projects/${projectId}/${master ? "master" : "records"}`;
  const [fileId, setFileId] = useState("");
  const vq = master ? `view=${view}` : "";
  const info = useLoad<Info>(() => api(`${base}${fileId ? `?file_id=${fileId}` : vq ? `?${vq}` : ""}`), [base, fileId, vq]);
  const [thread, setThread] = useState<Thread | null>(null);
  const [people, setPeople] = useState<{ id: string; name: string; title: string; messages: string; replies: string; status: string }[] | null>(null);
  const d = info.data;
  const [q, setQ] = useState("");
  const [sent, setSent] = useState("");
  const [filters, setFilters] = useState<Filter[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [sort, setSort] = useState<{ col: number; dir: "asc" | "desc" } | null>(null);
  const [page, setPage] = useState(0);
  const [hidden, setHidden] = useState<Set<number> | null>(null);
  const [res, setRes] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState<Row | null>(null);
  const dlg = useRef<HTMLDialogElement>(null);

  useEffect(() => { const t = setTimeout(() => { setSent(q); setPage(0); }, 250); return () => clearTimeout(t); }, [q]);
  useEffect(() => { setFilters([]); setSort(null); setPage(0); setHidden(null); setQ(""); }, [d?.file?.id]);
  const body = JSON.stringify({ file_id: d?.file?.id ?? null, q: sent, sort, offset: page * PAGE, limit: PAGE, filters: filters.filter(active) });
  useEffect(() => {
    if (!d?.file) return;
    let live = true;
    setBusy(true);
    api<Result>(`${base}/search${vq ? `?${vq}` : ""}`, { method: "POST", json: JSON.parse(body) })
      .then((r) => live && setRes(r)).catch((e) => toast(e.message)).finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [body, base, vq]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (shown) dlg.current?.showModal(); }, [shown]);
  useEffect(() => { if (info.data && onLoaded) onLoaded(info.data); }, [info.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setThread(null);
    setPeople(null);
    const id = master && shown && d?.columns[0]?.name === "ID" ? shown.cells[0] : "";
    if (!id) return;
    let live = true;
    if (view === "companies") {
      api<{ people: any[] }>(`${base}/people?company=${encodeURIComponent(id)}`).then((t) => live && setPeople(t.people)).catch(() => {});
      return () => { live = false; };
    }
    api<Thread>(`${base}/messages?prospect=${encodeURIComponent(id)}`).then((t) => live && setThread(t)).catch(() => {});
    return () => { live = false; };
  }, [shown]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) return info.error ? <div className="card empty">{/not found/i.test(info.error) ? "This project was not found, or you do not have access to it." : info.error} <Link to="/">Back to projects</Link></div> : <Status error="" loading />;
  const cols = d.columns;
  const filtered = new Set(filters.filter(active).map((f) => f.col));
  const pick = (g: string, n: number) => cols.filter((c) => c.group === g && c.filled > 0).slice(0, n);  // in the master the main columns are always shown, as long as something is in them
  const firstColumns = master
    ? view === "companies"
      ? [...cols.filter((c) => c.name === "ID"), ...pick("Firmographics", 4), ...cols.filter((c) => c.group === "Outreach")]
      : [...cols.filter((c) => c.name === "ID"), ...pick("Person", 3), ...pick("Firmographics", 3), ...cols.filter((c) => ["Messages", "Replies", "Latest status", "Completeness %"].includes(c.name))]
    : cols.filter((c) => !c.activity && c.filled >= 0.3).slice(0, 8);
  const visible = hidden ? cols.filter((c) => !hidden.has(c.i) || filtered.has(c.i)).slice(0, 200)
    : [...firstColumns, ...cols.filter((c) => c.activity && filtered.has(c.i))];  // an activity column you filter on is shown, to see why a row matched
  const byIndex = (i: number) => cols.find((c) => c.i === i)!;
  const setFilter = (f: Filter) => setFilters((all) => [...all.filter((x) => x.col !== f.col), f]);
  const addFilter = (i: number) => {
    const c = byIndex(i);
    if (!filters.some((x) => x.col === i)) setFilter({ col: i, op: c.kind === "choice" ? "in" : c.kind === "number" ? "range" : c.kind === "date" ? "dates" : "contains", values: [], min: null, max: null, text: "", after: "", before: "" });
    setOpen(i);
  };
  const words = sent.split(/\s+/).filter(Boolean);
  const wordsFor = (i: number) => { const f = filters.find((x) => x.col === i && x.op === "contains" && x.text.trim()); return f ? [...words, f.text.trim()] : words; };
  const total = res?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const sortBy = (i: number) => { setSort((s) => (s?.col === i ? (s.dir === "asc" ? { col: i, dir: "desc" } : null) : { col: i, dir: "asc" })); setPage(0); };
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

      {!d.file && !info.error && d.problems.length === 0 && <div className="card empty">Upload a spreadsheet to the project, or link a Google Sheet, and its main list appears here. <Link to={`/projects/${d.project.id}`}>Go to the files</Link></div>}

      {d.file && (
        <>
          <div className="card pad stack" style={{ gap: 10 }}>
            <div className="row" style={{ flexWrap: "wrap" }}>
              <input type="search" style={{ flex: "1 1 280px" }} aria-label="Search all columns" placeholder="Search every column… (every word must match)" value={q} onChange={(e) => setQ(e.target.value)} />
              <select aria-label="Add a filter" value="" onChange={(e) => e.target.value !== "" && addFilter(Number(e.target.value))}>
                <option value="">Add a filter…</option>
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
            {filters.filter(active).length > 0 && (
              <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
                {filters.filter(active).map((f) => (
                  <span key={f.col} className="chip on">
                    <span onClick={() => setOpen(f.col)} style={{ cursor: "pointer" }}>{describe(f, byIndex(f.col))}</span>{" "}
                    <button className="linkish" aria-label={`Remove filter ${byIndex(f.col).name}`} onClick={() => setFilters((all) => all.filter((x) => x.col !== f.col))}>×</button>
                  </span>
                ))}
                <button className="btn sm" onClick={() => setFilters([])}>Clear filters</button>
              </div>
            )}
            {open !== null && filters.find((f) => f.col === open) && (
              <div style={{ position: "relative" }}>
                <FilterEditor col={byIndex(open)} value={filters.find((f) => f.col === open)!} onChange={(f) => { setFilter(f); setPage(0); }} onDone={() => { setOpen(null); setFilters((all) => all.filter(active)); }} />
              </div>
            )}
            {!d.can_reveal && cols.some((c) => c.sensitive) && <div className="small">Emails and phone numbers are shown partly hidden for people who can only view this project, and are not searched.</div>}
          </div>

          <div className="card" style={{ overflow: "hidden", opacity: busy ? 0.7 : 1 }}>
            <div className="row between pad" style={{ padding: "10px 14px" }}>
              <strong>{total.toLocaleString()} {total === 1 ? "record" : "records"}</strong>
              <div className="row">
                <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="small">Page {page + 1} of {pages}</span>
                <button className="btn sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            </div>
            <div className="scroll"><table>
              <thead>
                {groups.length > 0 && <tr><th />{groups.map((g, i) => <th key={i} colSpan={g.n} className="small" style={{ textAlign: "left" }}>{g.name}</th>)}</tr>}
                <tr><th>Row</th>{visible.map((c) => (
                  <th key={c.i} scope="col" aria-sort={sort?.col === c.i ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
                    <button className="linkish" onClick={() => sortBy(c.i)}>{c.name}{sort?.col === c.i ? (sort.dir === "asc" ? " ▲" : " ▼") : ""}</button>
                  </th>))}</tr>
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

      <dialog ref={dlg} className="dlg" style={{ width: "min(560px, calc(100vw - 32px))" }} onClose={() => setShown(null)}>
        {shown && (
          <form method="dialog">
            <div className="row between"><h2 style={{ margin: 0 }}>{master ? (view === "companies" ? shown.cells[1] || shown.cells[0] : shown.cells[0]) : `Row ${shown.row}`}</h2><button className="btn sm" value="close">Close</button></div>
            <div className="scroll" style={{ maxHeight: "60vh" }}>
              <table><tbody>
                {cols.filter((c) => shown.cells[c.i]).map((c) => <tr key={c.i}><th scope="row" style={{ width: "40%" }}>{c.name}{c.group && <div className="small">{c.group}</div>}</th><td style={{ wordBreak: "break-word" }}><Hl text={shown.cells[c.i]} words={wordsFor(c.i)} /></td></tr>)}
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
                  <strong>{thread.messages.length} {thread.messages.length === 1 ? "message" : "messages"}</strong>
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
