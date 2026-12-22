import { useState } from "react";
import { Icon } from "./ui";
import { Link } from "react-router-dom";
import { api } from "./api";
import { useApp, useLoad } from "./ctx";

type Column = { suggested?: string; column: string; variable: string; how: string; samples?: string[] };
type Issue = { variable: string; column: string; problem: string; count: number; examples: { row: number; value: string }[] };
type Data = { unreadable?: boolean; status: string; unmapped: number; problems: number; model_version_no: number; can_decide: boolean; variables: { name: string; label: string }[];
  sheets: { sheet: string; rows: number; columns: Column[]; issues: Issue[]; missing_required: string[] }[] } | null;
const HOW: Record<string, string> = { name: "same name", label: "label", alias: "alias in the model", remembered: "remembered choice", auto: "matched automatically", extra: "not in the model", empty: "no data in this column" };

/** How a spreadsheet's columns map to the project's client model. */
export default function MappingPanel({ fileId, projectId }: { fileId: string; projectId: string }) {
  const { toast } = useApp();
  const m = useLoad<Data>(() => api(`/files/${fileId}/mapping`), [fileId]);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [open, setOpen] = useState(false);
  if (!m.data) return null;
  const d = m.data;
  const all = d.sheets.flatMap((x) => x.columns);
  const matched = all.filter((c) => c.variable).length;
  const extra = all.filter((c) => c.how === "extra").length;
  const issues = d.sheets.reduce((n, x) => n + x.issues.length + x.missing_required.length, 0);
  const picked = Object.entries(choice).filter(([, v]) => v !== "");
  const save = async () => {
    try {
      await api(`/files/${fileId}/mapping`, { method: "PUT", json: { columns: Object.fromEntries(picked.map(([c, v]) => [c, v === "__ignore__" ? null : v])) } });
      toast("Saved. The same columns in other files of this project are matched the same way.");
      setChoice({});
    } catch (err: any) { toast(err.message); }
    m.reload();
  };
  return (
    <div className="card">
      <button type="button" className="map-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="grow"><strong>Client model</strong><span className="small"> · version {d.model_version_no}</span></span>
        <span className="pill good">{matched} matched</span>
        {extra > 0 && <span className="pill grey">{extra} not in the model</span>}
        {issues > 0 && <span className="pill warn">{issues} to look at</span>}
        <span className={"map-chev" + (open ? " open" : "")}><Icon name="chevron" size={16} /></span>
      </button>
      {open && <div className="pad small" style={{ borderTop: "1px solid var(--line)" }}>Every column is matched to a variable of <Link to={`/projects/${projectId}/model`}>the project’s client model</Link> automatically.</div>}
      {open && d.unreadable && <div className="banner" style={{ margin: 16 }}>The file’s contents are no longer in storage, so these results are from the last time it could be read. On this test setup files are cleared whenever the service restarts or redeploys. Upload the file again to refresh them.</div>}
      {open && d.sheets.map((s) => (
        <details key={s.sheet} className="map-sheet" open={d.sheets.length === 1}>
          <summary><strong>{s.sheet}</strong> <span className="small">· {s.columns.filter((c) => c.variable).length} of {s.columns.length} columns matched{s.issues.length + s.missing_required.length > 0 ? ` · ${s.issues.length + s.missing_required.length} to look at` : ""}</span></summary>
        <div className="pad stack">
          <div className="scroll map-scroll"><table className="diff">
            <thead><tr><th>Column in the file</th><th>Variable in the model</th><th>Matched by</th></tr></thead>
            <tbody>{s.columns.map((c) => (
              <tr key={c.column}>
                <td>{c.column}{c.samples && c.samples.length > 0 && <div className="small clamp2">Values like: {c.samples.join(", ")}</div>}</td>
                <td>{c.how === "empty" ? <span className="small">—</span> : c.variable ? c.variable : c.how === "extra" ? (
                  <span className="small">Not part of the model{d.can_decide && (
                    <> · <select aria-label={`Use ${c.column} as a variable`} style={{ height: 30 }} value={choice[c.column] ?? ""} onChange={(e) => setChoice({ ...choice, [c.column]: e.target.value })}>
                      <option value="">Change…</option>
                      {d.variables.filter((v) => !s.columns.some((x) => x.variable === v.name)).map((v) => <option key={v.name} value={v.name}>{v.name}{v.label && ` (${v.label})`}</option>)}
                    </select></>)}</span>
                ) : <span className="small">Not part of the model</span>}</td>
                <td className="small">{c.how === "auto" && typeof (c as any).score === "number" && (c as any).score < 0.9 ? "matched automatically (likely)" : HOW[c.how] ?? ""}</td>
              </tr>
            ))}</tbody>
          </table></div>
          {s.missing_required.length > 0 && <div className="error">Required by the model but not in this file: {s.missing_required.join(", ")}</div>}
          {s.issues.length > 0 && (
            <div className="scroll"><table className="diff">
              <thead><tr><th>Variable</th><th>Problem</th><th>Rows</th><th>Examples</th></tr></thead>
              <tbody>{s.issues.map((i, n) => <tr key={n}><td>{i.variable}</td><td>{i.problem}</td><td className="num">{i.count} of {s.rows}</td><td className="small">{i.examples.map((e) => `row ${e.row}${e.value ? `: ${e.value}` : ""}`).join(" · ")}</td></tr>)}</tbody>
            </table></div>
          )}
        </div>
        </details>
      ))}
      {open && picked.length > 0 && <div className="pad row"><button className="btn pri" onClick={save}>Save changes</button><span className="small">Optional. Your choice is remembered for this project.</span></div>}
    </div>
  );
}
