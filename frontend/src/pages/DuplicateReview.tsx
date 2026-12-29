import { Fragment, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, day, Finding } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Row = { no: number; cells: string[]; mark: "" | "keep" | "dup" | "same" | "diff"; note: string; group?: number };
type Tab = { name: string; headers: string[]; rows: Row[]; total: number; cut: boolean; removable: number };
type Side = { side: "file" | "other"; file: NonNullable<Finding["other"]>; version: number; why_not: string; warning: string; tabs: Tab[] };
type Cell = { tab: string; no: number; cells: string[] };
type Review = Finding & { sides: Side[]; pairs: { headers: string[]; diff: number[]; file: Cell; other: Cell }[]; pair_count: number };

const TITLE: Record<string, string> = { repeated_rows: "Rows repeated inside one file", row_overlap: "The same rows in two files", row_conflict: "Same record, different details" };
const id = (tab: string, no: number) => `${tab}\u0000${no}`;

/** One possible duplicate shown as the sheets themselves, with what matches (or differs) highlighted. */
export default function DuplicateReview() {
  const { findingId } = useParams();
  const { toast, confirm } = useApp();
  const go = useNavigate();
  const [everything, setEverything] = useState(false);
  const [keep, setKeep] = useState<Record<string, Set<string>>>({ file: new Set(), other: new Set() }); // unticked rows
  const [busy, setBusy] = useState(false);
  const r = useLoad<Review>(() => api(`/duplicates/${findingId}${everything ? "?everything=true" : ""}`), [findingId, everything]);
  const d = r.data;

  const toggle = (side: string, key: string) => setKeep((k) => {
    const next = new Set(k[side]);
    next.has(key) ? next.delete(key) : next.add(key);
    return { ...k, [side]: next };
  });
  const ticked = (s: Side) => (d!.pairs.length ? d!.pair_count : s.tabs.reduce((n, t) => n + t.removable, 0)) - keep[s.side].size;

  async function remove(s: Side) {
    const n = ticked(s);
    const ok = await confirm(`The file as it is now stays in its version history, so you can restore it.${s.warning ? " " + s.warning : ""}`,
      { title: `Remove ${n.toLocaleString()} ${n === 1 ? "row" : "rows"} from “${s.file.name}”?`, action: "Remove rows", danger: true });
    if (!ok) return;
    setBusy(true);
    try {
      await api(`/duplicates/${d!.id}/remove-rows`, { method: "POST", json: { side: s.side, version: s.version, keep: [...keep[s.side]].map((k) => { const [tab, no] = k.split("\u0000"); return [tab, Number(no)]; }) } });
      toast(`${n.toLocaleString()} ${n === 1 ? "row" : "rows"} removed. The earlier version is in the file's history.`);
      go(`/files/${s.file.id}`);
    } catch (e: any) { toast(e.message); setBusy(false); }
  }
  async function keepAll() {
    try { await api(`/duplicates/${d!.id}/keep`, { method: "POST" }); toast("Kept. This will not be flagged again."); go("/duplicates"); }
    catch (e: any) { toast(e.message); }
  }
  async function trash(s: Side) {
    if (!(await confirm("It can be restored from the trash for 30 days.", { title: `Move “${s.file.name}” to the trash?`, action: "Move to trash", danger: true }))) return;
    try { await api(`/files/${s.file.id}`, { method: "DELETE" }); toast(`${s.file.name} moved to trash`); go("/duplicates"); }
    catch (e: any) { toast(e.message); }
  }

  const actions = (s: Side) => (
    <div className="row" style={{ flexWrap: "wrap", gap: 8, alignItems: "center" }}>
      {!s.why_not && <button className="btn danger solid" disabled={busy || ticked(s) <= 0} onClick={() => remove(s)}>Remove {ticked(s).toLocaleString()} ticked {ticked(s) === 1 ? "row" : "rows"}{d!.sides.length > 1 ? ` from ${s.file.name}` : ""}</button>}
      {s.file.can_edit && <button className="btn" onClick={() => trash(s)}>Move {d!.sides.length > 1 ? s.file.name : "the file"} to trash</button>}
      {s.why_not && <span className="small">{s.why_not}</span>}
      {s.warning && <div className="banner" style={{ width: "100%" }}>{s.warning}</div>}
    </div>
  );

  const noted = (t: Tab) => t.rows.some((r) => r.note);
  // a divider between groups of repeats, or where rows of the sheet are left out
  const apart = (a: Row, b: Row) => (!everything && b.group !== undefined ? a.group !== b.group : b.no > a.no + 1);

  const table = (s: Side, t: Tab) => (
    <table className="dupsheet grid-table">
      <thead><tr><th aria-label="Remove" /><th>Row</th>{noted(t) && <th />}{t.headers.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
      <tbody>
        {t.rows.map((row, i) => {
          const key = id(t.name, row.no);
          const flagged = row.mark === "dup" || row.mark === "same";
          return (
            <Fragment key={row.no}>
              {i > 0 && apart(t.rows[i - 1], row) && <tr className="gap"><td colSpan={t.headers.length + 3} /></tr>}
              <tr className={row.mark === "keep" ? "keep" : flagged ? "dup" : ""}>
                <td>{flagged && !s.why_not && <input type="checkbox" aria-label={`Remove row ${row.no}`} checked={!keep[s.side].has(key)} onChange={() => toggle(s.side, key)} />}</td>
                <td className="num">{row.no}</td>
                {noted(t) && <td className="note">{row.note}</td>}
                {t.headers.map((_, j) => <td key={j} title={row.cells[j]}>{row.cells[j]}</td>)}
              </tr>
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );

  return (
    <div className="stack wide" style={{ gap: 14 }}>
      <nav className="crumb" aria-label="Breadcrumb"><Link to="/duplicates">Possible duplicates</Link> / Review</nav>
      <Status error={r.error} loading={r.loading && !d} />
      {d && (
        <>
          <div>
            <h1>{TITLE[d.kind]}</h1>
            <div className="sub">{d.project.name} · found {day(d.created_at)}. Nothing is removed until you press a button.</div>
          </div>
          <div className="row between" style={{ flexWrap: "wrap", gap: 8 }}>
            <div className="legend">
              {d.kind === "repeated_rows" && <><span className="keep">First copy (stays)</span><span className="dup">Repeat (ticked for removal)</span></>}
              {d.kind === "row_overlap" && <span className="dup">Identical in both files</span>}
              {d.kind === "row_conflict" && <span className="diff">What differs</span>}
            </div>
            <div className="row" style={{ gap: 8 }}>
              {d.kind !== "row_conflict" && <label className="checkline"><input type="checkbox" checked={everything} onChange={(e) => setEverything(e.target.checked)} /> Show the whole sheet</label>}
              <button className="btn" onClick={keepAll}>{d.other ? "Keep both" : "Keep everything"}</button>
            </div>
          </div>

          {d.kind === "row_conflict" ? (
            <>
              <div className="small">Choose which file to remove the ticked rows from. Untick a row to leave it where it is.</div>
              {d.sides.map((s) => <div key={s.side}>{actions(s)}</div>)}
              <div className="card scroll">
                <table className="dupsheet grid-table">
                  <thead><tr><th aria-label="Remove" /><th>File</th><th>Row</th>{d.pairs[0]?.headers.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
                  <tbody>
                    {d.pairs.map((p, n) => (
                      <Fragment key={n}>
                        {n > 0 && <tr className="gap"><td colSpan={p.headers.length + 3} /></tr>}
                        {d.sides.map((s) => {
                          const c = p[s.side];
                          const key = id(c.tab, c.no);
                          return (
                            <tr key={s.side}>
                              <td>{!s.why_not && <input type="checkbox" aria-label={`Remove row ${c.no} from ${s.file.name}`} checked={!keep[s.side].has(key)} onChange={() => toggle(s.side, key)} />}</td>
                              <td>{s.file.name}{c.tab !== "Sheet" && <span className="small"> · {c.tab}</span>}</td>
                              <td className="num">{c.no}</td>
                              {p.headers.map((_, j) => <td key={j} className={p.diff.includes(j) ? "diff" : ""} title={c.cells[j]}>{c.cells[j]}</td>)}
                            </tr>
                          );
                        })}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
              {d.pair_count > d.pairs.length && <div className="small">Showing {d.pairs.length} of {d.pair_count} records. The buttons cover all of them.</div>}
            </>
          ) : (
            <div className={d.sides.length > 1 ? "dupsides" : "stack"}>
              {d.sides.map((s) => (
                <div key={s.side} className="stack" style={{ gap: 8, minWidth: 0 }}>
                  <div><strong><Link to={`/files/${s.file.id}`}>{s.file.name}</Link></strong> <span className="small">· {s.file.uploader} · {day(s.file.uploaded_at)}</span></div>
                  {actions(s)}
                  {s.tabs.map((t) => (
                    <div key={t.name} className="stack" style={{ gap: 4 }}>
                      {t.name !== "Sheet" && <div className="small">Tab “{t.name}” · {t.total.toLocaleString()} rows</div>}
                      <div className="card dupscroll">{table(s, t)}</div>
                      {t.cut && <div className="small">Only the first {t.rows.length.toLocaleString()} rows are shown. The button still covers every flagged row.</div>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
