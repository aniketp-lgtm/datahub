import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Variable = { priority?: number; name: string; label: string; type: string; unit: string; required: boolean; allowed: string[]; min: number | null; max: number | null; key: boolean; aliases: string[]; description: string; group?: string; role?: string };
type TabNote = { tab: string; role: string; rows: number; columns: number; note: string };
type Version = { version_no: number; source: string; note: string; created_at: string; by: string; variable_count: number; variables?: Variable[]; report?: TabNote[] };
type Changes = { added: string[]; removed: string[]; changed: { name: string; fields: { field: string; from: any; to: any }[] }[] };
type Data = {
  project: { id: string; name: string }; can_manage: boolean; google_ready: boolean; service_account_email: string | null; sheet_url: string;
  current: Version | null; draft: (Version & { errors: string[]; changes: Changes; same_as_current: boolean }) | null; versions: Version[];
  files: { id: string; name: string; status: string; unmapped: number; problems: number }[];
};

const show = (v: any) => (Array.isArray(v) ? v.join(", ") || "none" : v === true ? "yes" : v === false ? "no" : v === null || v === "" ? "none" : String(v));
const rules = (v: Variable) => [v.required && "required", v.key && "identifies a record", v.allowed.length > 0 && `one of: ${v.allowed.join(", ")}`, v.min !== null && `min ${v.min}`, v.max !== null && `max ${v.max}`].filter(Boolean).join(" · ");

function Variables({ list }: { list: Variable[] }) {
  return (
    <div className="scroll"><table>
      <thead><tr><th>Variable</th><th>Importance</th><th>Type</th><th>Unit</th><th>Rules</th><th>Also matches columns named</th></tr></thead>
      <tbody>{list.map((v) => (
        <tr key={v.name}><th scope="row">{v.name}{v.role === "activity" && <> <span className="pill grey">Activity</span></>}{v.group && <> <span className="pill">{v.group}</span></>}{v.description && <div className="small">{v.description}</div>}</th><td>{v.priority ? <span className={"pill " + (v.priority === 1 ? "dark" : v.priority === 2 ? "" : "grey")}>{v.priority === 1 ? "Highest" : v.priority === 2 ? "High" : v.priority === 3 ? "Normal" : "Low"}</span> : null}</td><td>{v.type}</td><td>{v.unit}</td><td>{rules(v)}</td><td>{[v.label, ...v.aliases].filter(Boolean).join(", ")}</td></tr>
      ))}</tbody>
    </table></div>
  );
}

const ROLE: Record<string, string> = { master: "Main list", activity: "Activity", records: "Separate list", reference: "Skipped", definitions: "Variable list", split: "Split" };

function TabReport({ list }: { list: TabNote[] }) {
  if (!list.length) return null;
  return (
    <details>
      <summary>How each tab was read</summary>
      <div className="stack" style={{ gap: 6, marginTop: 8 }}>
        {list.map((t, i) => (
          <div key={i}><span className={"pill " + (t.role === "reference" ? "grey" : t.role === "master" ? "dark" : "")}>{ROLE[t.role] ?? t.role}</span> {t.tab && <strong>{t.tab}</strong>} <span className="small">{t.note}</span></div>
        ))}
      </div>
    </details>
  );
}

export default function Model() {
  const { projectId } = useParams();
  const { toast, confirm } = useApp();
  const m = useLoad<Data>(() => api(`/projects/${projectId}/model`), [projectId]);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const d = m.data;
  useEffect(() => { if (d) setUrl(d.sheet_url); }, [d?.sheet_url]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) return m.error ? <div className="card empty">This project was not found, or you do not have access to it. <Link to="/">Back to projects</Link></div> : <Status error="" loading />;
  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true);
    try { await fn(); toast(ok); } catch (err: any) { toast(err.message); }
    setBusy(false);
    m.reload();
    window.setTimeout(m.reload, 2500); // files are re-checked in the background after a publish
  };
  const base = `/projects/${projectId}/model`;
  const upload = (f: File) => {
    const form = new FormData();
    form.append("file", f);
    act(() => api(`${base}/upload`, { method: "POST", form }), "Model read. Review it below.");
    if (input.current) input.current.value = "";
  };
  const dr = d.draft;
  const noChange = dr && dr.changes.added.length + dr.changes.removed.length + dr.changes.changed.length === 0;

  return (
    <>
      <div className="small"><Link to={`/projects/${d.project.id}`}>{d.project.name}</Link> / Client model</div>
      <div className="row between">
        <div>
          <h1>Client model</h1>
          <div className="sub">The model defines this project's variables. Every spreadsheet uploaded to the project is matched to it and checked against its rules.</div>
        </div>
        <a className="btn" href="/api/model-template">Download the optional template</a>
      </div>

      {d.can_manage && (
        <div className="card pad stack">
          <h2>Where the model lives</h2>
          <div className="row">
            <input type="text" style={{ flex: "1 1 320px" }} aria-label="Link to the Google Sheet" placeholder="Link to the Google Sheet (https://docs.google.com/spreadsheets/d/…)" value={url} onChange={(e) => setUrl(e.target.value)} />
            <button className="btn" disabled={busy || !url.trim() || url === d.sheet_url} onClick={() => act(() => api(`${base}/connection`, { method: "PUT", json: { sheet_url: url } }), "Sheet connected")}>Save link</button>
            <button className="btn pri" disabled={busy || !d.sheet_url || !d.google_ready} onClick={() => act(() => api(`${base}/fetch`, { method: "POST" }), "Sheet read. Review it below.")}>Check the sheet for changes</button>
          </div>
          {d.google_ready
            ? <div className="small">DataHub only reads the sheet. Share it with <strong>{d.service_account_email}</strong> as a Viewer. DataHub reads every tab and works out the variables itself, so no particular layout or tab name is needed.</div>
            : <div className="banner">Google Sheets is not connected on this site yet (an administrator has to add the Google service account). Until then, upload the model as a file.</div>}
          <div className="row">
            <input ref={input} type="file" accept=".xlsx,.csv" hidden onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
            <button className="btn sm" disabled={busy} onClick={() => input.current?.click()}>Upload the model as a file (any layout, any tabs)</button>
          </div>
        </div>
      )}

      {dr && (
        <div className="card pad stack">
          <div className="row between"><h2>Waiting for approval</h2><span className="small">Read from {dr.source} · {when(dr.created_at)} · {dr.by}</span></div>
          {dr.errors.length > 0 ? (
            <div className="error"><strong>Fix these in the sheet, then check again:</strong><ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{dr.errors.map((e, i) => <li key={i}>{e}</li>)}</ul></div>
          ) : noChange ? <div>Nothing has changed since version {d.current?.version_no}.</div> : (
            <>
              <div>{d.current ? `Compared with version ${d.current.version_no}:` : `First version: ${dr.variable_count} variables.`}</div>
              {d.current && (
                <div className="stack" style={{ gap: 6 }}>
                  {dr.changes.added.length > 0 && <div><span className="pill good">Added</span> {dr.changes.added.join(", ")}</div>}
                  {dr.changes.removed.length > 0 && <div><span className="pill bad">Removed</span> {dr.changes.removed.join(", ")}</div>}
                  {dr.changes.changed.map((c) => <div key={c.name}><span className="pill warn">Changed</span> <strong>{c.name}</strong>: {c.fields.map((f) => `${f.field} ${show(f.from)} → ${show(f.to)}`).join("; ")}</div>)}
                </div>
              )}
              <TabReport list={dr.report ?? []} />
              {!d.current && <Variables list={dr.variables ?? []} />}
              <div className="row">
                <input type="text" style={{ flex: "1 1 240px" }} aria-label="Note" placeholder="Note about this version (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
                <button className="btn ok" disabled={busy} onClick={() => act(() => api(`${base}/publish`, { method: "POST", json: { note } }), "Model published. The project's spreadsheets are being re-checked.").then(() => setNote(""))}>Approve and publish</button>
              </div>
            </>
          )}
          <div><button className="btn sm" disabled={busy} onClick={() => act(() => api(`${base}/draft`, { method: "DELETE" }), "Discarded")}>Discard</button></div>
        </div>
      )}

      <div className="card">
        <div className="pad"><h2>{d.current ? `Published model, version ${d.current.version_no}` : "No model published yet"}</h2>
          <div className="small">{d.current ? `${d.current.variable_count} variables · published ${when(d.current.created_at)} by ${d.current.by}` : d.can_manage ? "Upload any spreadsheet that describes the client above; DataHub reads every tab and works out the variables." : "A project manager publishes the model."}</div></div>
        {d.current && <TabReport list={d.current.report ?? []} />}
        {d.current && <Variables list={d.current.variables ?? []} />}
      </div>

      {d.current && (
        <div className="card scroll">
          <div className="pad"><h2>Spreadsheets in this project</h2><div className="small">Columns that match no variable wait for a project manager. Open a file to match them or see the values that break a rule.</div></div>
          {d.files.length === 0 ? <div className="empty">No spreadsheets have been checked yet.</div> : (
            <table>
              <thead><tr><th>File</th><th>Matching</th><th>Values that break a rule</th></tr></thead>
              <tbody>{d.files.map((f) => (
                <tr key={f.id}><th scope="row"><Link className="linkish" to={`/files/${f.id}`}>{f.name}</Link></th>
                  <td>{f.unmapped > 0 ? <span className="pill warn">{f.unmapped} {f.unmapped === 1 ? "column" : "columns"} to match</span> : <span className="pill good">All columns matched</span>}</td>
                  <td className="num">{f.problems || "None"}</td></tr>
              ))}</tbody>
            </table>
          )}
        </div>
      )}

      {d.versions.length > 1 && (
        <div className="card scroll">
          <div className="pad"><h2>Version history</h2><div className="small">Restoring publishes the old content again as a new version, so the history is never rewritten.</div></div>
          <table>
            <thead><tr><th>Version</th><th>Published</th><th>By</th><th>Source</th><th>Note</th><th></th></tr></thead>
            <tbody>{d.versions.map((v) => (
              <tr key={v.version_no}><th scope="row">v{v.version_no}{v.version_no === d.current?.version_no && <> <span className="pill good">Current</span></>}</th>
                <td className="num">{when(v.created_at)}</td><td>{v.by}</td><td>{v.source}</td><td>{v.note}</td>
                <td>{v.version_no !== d.current?.version_no && <button className="btn sm" disabled={busy} onClick={async () => (await confirm("Its content is published again as a new version. Nothing in the history is changed.", { title: `Restore version ${v.version_no}?`, action: "Restore" })) && act(() => api(`${base}/versions/${v.version_no}/restore`, { method: "POST" }), `Version ${v.version_no} restored`)}>Restore</button>}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </>
  );
}
