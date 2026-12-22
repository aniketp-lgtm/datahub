import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "./api";
import { useApp, useLoad } from "./ctx";

type Column = { suggested?: string; column: string; variable: string; how: string; samples?: string[] };
type Issue = { variable: string; column: string; problem: string; count: number; examples: { row: number; value: string }[] };
type Data = { status: string; unmapped: number; problems: number; model_version_no: number; can_decide: boolean; variables: { name: string; label: string }[];
  sheets: { sheet: string; rows: number; columns: Column[]; issues: Issue[]; missing_required: string[] }[] } | null;
const HOW: Record<string, string> = { name: "same name", label: "label", alias: "alias in the model", remembered: "remembered choice", auto: "matched automatically", empty: "no data in this column" };

/** How a spreadsheet's columns map to the project's client model. */
export default function MappingPanel({ fileId, projectId }: { fileId: string; projectId: string }) {
  const { toast } = useApp();
  const m = useLoad<Data>(() => api(`/files/${fileId}/mapping`), [fileId]);
  const [choice, setChoice] = useState<Record<string, string>>({});
  if (!m.data) return null;
  const d = m.data;
  const open = d.sheets.flatMap((s) => s.columns).filter((c) => c.how === "none");
  const value = (c: Column) => choice[c.column] ?? c.suggested ?? "";
  const picked: [string, string][] = open.map((c): [string, string] => [c.column, value(c)]).filter(([, v]) => v !== "");
  const suggestions = open.filter((c) => c.suggested && choice[c.column] === undefined).length;
  const save = async () => {
    try {
      await api(`/files/${fileId}/mapping`, { method: "PUT", json: { columns: Object.fromEntries(picked.map(([c, v]) => [c, v === "__ignore__" ? null : v])) } });
      toast("Approved. The same columns in other files of this project are matched the same way.");
      setChoice({});
    } catch (err: any) { toast(err.message); }
    m.reload();
  };
  return (
    <div className="card">
      <div className="pad row between" style={{ borderBottom: "1px solid var(--line)" }}>
        <div><h2>Client model</h2><div className="small">Checked against <Link to={`/projects/${projectId}/model`}>version {d.model_version_no} of the model</Link>.</div></div>
        {d.unmapped > 0 ? <span className="pill warn">{d.unmapped} {d.unmapped === 1 ? "column" : "columns"} to match</span> : <span className="pill good">All columns matched</span>}
      </div>
      {d.sheets.map((s) => (
        <div key={s.sheet} className="pad stack" style={{ borderBottom: "1px solid var(--line)" }}>
          {d.sheets.length > 1 && <strong>{s.sheet}</strong>}
          <div className="scroll"><table className="diff">
            <thead><tr><th>Column in the file</th><th>Variable in the model</th><th>Matched by</th></tr></thead>
            <tbody>{s.columns.map((c) => (
              <tr key={c.column}>
                <td>{c.column}{c.samples && c.samples.length > 0 && <div className="small">Values like: {c.samples.join(", ")}</div>}</td>
                <td>{c.how === "empty" ? <span className="small">—</span> : c.how !== "none" ? (c.variable || <span className="small">Not part of the model</span>) : d.can_decide ? (
                  <select aria-label={`Variable for ${c.column}`} style={{ height: 34 }} value={value(c)} onChange={(e) => setChoice({ ...choice, [c.column]: e.target.value })}>
                    <option value="">Choose…</option>
                    {d.variables.filter((v) => !s.columns.some((x) => x.variable === v.name)).map((v) => <option key={v.name} value={v.name}>{v.name}{v.label && ` (${v.label})`}</option>)}
                    <option value="__ignore__">Not part of the model</option>
                  </select>
                ) : <span className="pill warn">Waiting for a project manager</span>}</td>
                <td className="small">{c.how === "none" && c.suggested && choice[c.column] === undefined ? <span className="pill">suggested</span> : HOW[c.how] ?? ""}</td>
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
      ))}
      {picked.length > 0 && <div className="pad row"><button className="btn pri" onClick={save}>{suggestions > 0 ? `Approve ${picked.length} ${picked.length === 1 ? "match" : "matches"}` : "Save matches"}</button><span className="small">{suggestions > 0 ? "DataHub suggested these from the column names and values. Nothing is applied until you approve. " : ""}Your choice is remembered for this project.</span></div>}
    </div>
  );
}
