// Under a linked sheet: comments, cell history, earlier versions, and charts and summaries.
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { useApp } from "./ctx";
import ViewResult, { AGG_NAMES, ViewSpec } from "./SheetCharts";

type Tab = { title: string; rows: string[][] };
export type Spot = { tab: string; row: number; col: number };
type Comment = Spot & { id: string; text: string; value: string; who: string; at: string; resolved: boolean; can_resolve: boolean };
type Past = { old: string; new: string; who: string; at: string };
type Version = { id: number; at: string; who: string; why: string; tabs: string[] };
type Saved = ViewSpec & { id: string; title: string; tab: string; can_delete: boolean };
type Props = {
  fileId: string; tabs: Tab[]; rev: number; spot: Spot | null; openComments: number;
  canEdit: boolean; canRestore: boolean; goTo: (s: Spot) => void; restored: (sheet: unknown) => void; busy: () => boolean;
};

export const columnName = (col: number): string => (col >= 26 ? columnName(Math.floor(col / 26) - 1) : "") + String.fromCharCode(65 + (col % 26));
const where = (s: Spot) => `${s.tab}!${columnName(s.col)}${s.row + 1}`;
const when = (iso: string) => new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const NAMES = { comments: "Comments", history: "Cell history", versions: "Earlier versions", charts: "Charts and summaries" };

export default function SheetPanel({ fileId, tabs, rev, spot, openComments, canEdit, canRestore, goTo, restored, busy }: Props) {
  const { toast, confirm } = useApp();
  const [open, setOpen] = useState<keyof typeof NAMES | null>(null);
  const [comments, setComments] = useState<Comment[]>([]);
  const [past, setPast] = useState<Past[]>([]);
  const [versions, setVersions] = useState<Version[]>([]);
  const [views, setViews] = useState<Saved[]>([]);
  const [text, setText] = useState("");
  const [shownView, setShownView] = useState("");
  const base = `/files/${fileId}/sheet`;
  const fail = useCallback((e: unknown) => toast((e as Error).message), [toast]);
  const key = spot ? where(spot) : "";

  const loadComments = useCallback(() => api<Comment[]>(`${base}/comments`).then(setComments).catch(fail), [base, fail]);
  const loadViews = useCallback(() => api<Saved[]>(`${base}/views`).then(setViews).catch(fail), [base, fail]);
  useEffect(() => { if (open === "comments") loadComments(); }, [open, openComments, loadComments]);
  useEffect(() => { if (open === "charts") loadViews(); }, [open, rev, loadViews]);
  useEffect(() => { if (open === "versions") api<Version[]>(`${base}/versions`).then(setVersions).catch(fail); }, [open, rev, base, fail]);
  useEffect(() => {
    setPast([]);
    if (open === "history" && spot) api<Past[]>(`${base}/history?tab=${encodeURIComponent(spot.tab)}&row=${spot.row}&col=${spot.col}`).then(setPast).catch(fail);
  }, [open, key, rev, base, fail]);   // eslint-disable-line react-hooks/exhaustive-deps

  const send = async () => {
    if (!spot || !text.trim()) return;
    await api(`${base}/comments`, { method: "POST", json: { ...spot, text } }).then(() => { setText(""); loadComments(); }).catch(fail);
  };
  const restore = async (v: Version, tab: string) => {
    if (busy()) { toast("Still saving. Try again in a moment."); return; }
    if (!(await confirm(`Put the values and formulas of “${tab}” back to how they were on ${when(v.at)}? Everything entered since is replaced, for everyone. Formatting stays as it is, and the sheet as it is now is kept as a version too.`, { title: "Restore this version?", action: "Restore", danger: true }))) return;
    await api(`${base}/versions/${v.id}/restore`, { method: "POST", json: { tab } }).then((s) => { restored(s); toast("Restored"); }).catch(fail);
  };

  return (
    <div className="sheet-panel">
      <div className="sheet-panel-tabs">
        {(Object.keys(NAMES) as (keyof typeof NAMES)[]).map((k) => (
          <button key={k} type="button" className={`btn sm${open === k ? " primary" : ""}`} aria-expanded={open === k} onClick={() => setOpen(open === k ? null : k)}>
            {NAMES[k]}{k === "comments" && openComments ? ` (${openComments})` : ""}
          </button>
        ))}
      </div>

      {open === "comments" && (
        <div>
          {canEdit && spot && (
            <form className="comment-new" onSubmit={(e) => { e.preventDefault(); send(); }}>
              <input type="text" aria-label="New comment" placeholder={`Comment on ${key}`} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
              <button type="submit" className="btn sm" disabled={!text.trim()}>Comment</button>
            </form>
          )}
          {!comments.length && <p className="muted">No comments yet. Select a cell and write one. Comments are kept in DataHub, not in Google.</p>}
          <ul className="sheet-notes">
            {comments.map((c) => {
              const now = tabs.find((t) => t.title === c.tab)?.rows[c.row]?.[c.col] ?? "";
              return (
                <li key={c.id} className={c.resolved ? "done" : ""}>
                  <button type="button" className="linkish" onClick={() => goTo(c)}>{where(c)}</button> <strong>{c.who}</strong> <span className="muted">{when(c.at)}{c.resolved ? " · resolved" : ""}</span>
                  <p>{c.text}</p>
                  {now !== c.value && <p className="muted">The cell read “{c.value}” when this was written.</p>}
                  {!c.resolved && c.can_resolve && canEdit && <button type="button" className="btn sm" onClick={() => api(`${base}/comments/${c.id}/resolve`, { method: "POST" }).then(loadComments).catch(fail)}>Resolve</button>}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {open === "history" && (
        <div>
          <p className="muted">{spot ? `Changes to ${key} made from DataHub. Changes made directly in Google are not listed.` : "Select a cell."}</p>
          <ul className="sheet-notes">{past.map((p, i) => <li key={i}><strong>{p.who}</strong> <span className="muted">{when(p.at)}</span><p>“{p.old}” → “{p.new}”</p></li>)}</ul>
          {spot && !past.length && <p className="muted">No changes recorded.</p>}
        </div>
      )}

      {open === "versions" && (
        <div>
          <p className="muted">A copy of the values and formulas is kept before editing (at most one every 10 minutes) and before deleting, sorting or merging. The newest 20 are kept.</p>
          <ul className="sheet-notes">
            {versions.map((v) => (
              <li key={v.id}>
                <strong>{when(v.at)}</strong> <span className="muted">{v.why}, by {v.who}</span>
                {canRestore && (
                  <select aria-label={`Restore the version of ${when(v.at)}`} value="" onChange={(e) => { if (e.target.value) restore(v, e.target.value); }}>
                    <option value="">Restore a tab…</option>{v.tabs.map((t) => <option key={t}>{t}</option>)}
                  </select>
                )}
              </li>
            ))}
          </ul>
          {!versions.length && <p className="muted">No versions yet.</p>}
        </div>
      )}

      {open === "charts" && (
        <div>
          {canEdit && <NewView tabs={tabs} current={spot?.tab} save={(body) => api(`${base}/views`, { method: "POST", json: body }).then(loadViews).catch(fail)} />}
          {!views.length && <p className="muted">No charts or summaries saved for this sheet. They are kept in DataHub and do not appear in Google.</p>}
          <ul className="sheet-notes">
            {views.map((v) => {
              const rows = tabs.find((t) => t.title === v.tab)?.rows;
              const names = rows?.[0] ?? [];
              const name = (i: number | null) => (i === null ? "" : names[i] || `Column ${columnName(i)}`);
              return (
                <li key={v.id}>
                  <button type="button" className="linkish" aria-expanded={shownView === v.id} onClick={() => setShownView(shownView === v.id ? "" : v.id)}>{v.title}</button> <span className="muted">{v.tab}</span>
                  {v.can_delete && canEdit && <button type="button" className="btn sm" onClick={() => api(`${base}/views/${v.id}`, { method: "DELETE" }).then(loadViews).catch(fail)}>Remove</button>}
                  {shownView === v.id && (rows && v.group != null && v.value != null
                    ? <ViewResult rows={rows.slice(1)} spec={v} groupName={name(v.group)} valueName={name(v.value)} />
                    : <p className="muted">The tab or a column this used is gone.</p>)}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

function NewView({ tabs, current, save }: { tabs: Tab[]; current?: string; save: (body: Record<string, unknown>) => void }) {
  const [tab, setTab] = useState("");
  const [kind, setKind] = useState<ViewSpec["kind"]>("column");
  const [agg, setAgg] = useState<ViewSpec["agg"]>("count");
  const [group, setGroup] = useState(0);
  const [value, setValue] = useState(0);
  const [split, setSplit] = useState("");
  const chosen = tabs.find((t) => t.title === tab) ?? tabs.find((t) => t.title === current) ?? tabs[0];
  const width = Math.max(0, ...(chosen?.rows.map((r) => r.length) ?? []));
  const names = Array.from({ length: width }, (_, i) => chosen.rows[0]?.[i] || `Column ${columnName(i)}`);
  if (!width) return null;
  const columns = names.map((n, i) => <option key={i} value={i}>{n}</option>);
  const g = Math.min(group, width - 1), v = Math.min(value, width - 1);
  return (
    <form className="view-new" onSubmit={(e) => {
      e.preventDefault();
      save({ tab: chosen.title, kind, agg, group: g, value: v, split: kind === "table" && split !== "" ? Number(split) : null, title: `${AGG_NAMES[agg]} of ${names[v]} by ${names[g]}`.slice(0, 100) });
    }}>
      <label>Show <select value={kind} onChange={(e) => setKind(e.target.value as ViewSpec["kind"])}><option value="column">Column chart</option><option value="bar">Bar chart</option><option value="line">Line chart</option><option value="table">Summary table</option></select></label>
      {tabs.length > 1 && <label>Tab <select value={chosen.title} onChange={(e) => setTab(e.target.value)}>{tabs.map((t) => <option key={t.title}>{t.title}</option>)}</select></label>}
      <label>Group by <select value={g} onChange={(e) => setGroup(Number(e.target.value))}>{columns}</select></label>
      <label>Work out <select value={agg} onChange={(e) => setAgg(e.target.value as ViewSpec["agg"])}>{Object.entries(AGG_NAMES).map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></label>
      <label>of <select value={v} onChange={(e) => setValue(Number(e.target.value))}>{columns}</select></label>
      {kind === "table" && <label>Across <select value={split} onChange={(e) => setSplit(e.target.value)}><option value="">(nothing)</option>{columns}</select></label>}
      <button type="submit" className="btn sm">Save</button>
    </form>
  );
}
