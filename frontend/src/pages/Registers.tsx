import { useState } from "react";
import { api, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import { ShareStep } from "../ui";

type R = { id: string; project: { id: string; name: string } | null; sheet_url: string; last_synced_at: string | null; last_error: string; pending: boolean };
type Data = { google_ready: boolean; service_account_email: string | null; company: R | null; projects: R[]; all_projects: { id: string; name: string }[] };

export default function Registers() {
  const { toast, confirm } = useApp();
  const d = useLoad<Data>(() => api("/admin/registers"), []);
  const [company, setCompany] = useState("");
  const [add, setAdd] = useState({ project_id: "", sheet_url: "" });
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true);
    try { await fn(); toast(ok); } catch (err: any) { toast(err.message); }
    setBusy(false);
    d.reload();
  };
  const state = (r: R) => r.last_error ? <span className="pill bad">Problem</span> : !r.last_synced_at ? <span className="pill warn">Not written yet</span> : r.pending ? <span className="pill warn">Changes waiting</span> : <span className="pill good">Up to date</span>;
  const row = (r: R, label: string) => (
    <tr key={r.id}>
      <th scope="row">{label}<div className="small"><a href={r.sheet_url} target="_blank" rel="noreferrer">Open the sheet</a></div></th>
      <td>{state(r)}{r.last_error && <div className="small" style={{ color: "var(--bad)" }}>{r.last_error}</div>}</td>
      <td className="num">{r.last_synced_at ? when(r.last_synced_at) : "Never"}</td>
      <td><div className="row" style={{ flexWrap: "nowrap" }}>
        <button className="btn sm" disabled={busy} onClick={() => act(() => api(`/admin/registers/${r.id}/sync`, { method: "POST" }), "Register written to the sheet")}>Write now</button>
        <button className="btn sm danger" disabled={busy} onClick={async () => (await confirm("The sheet itself is left as it is.", { title: "Stop writing to this sheet?", action: "Disconnect", danger: true })) && act(() => api(`/admin/registers/${r.id}`, { method: "DELETE" }), "Disconnected")}>Disconnect</button>
      </div></td>
    </tr>
  );
  const data = d.data;
  const free = (data?.all_projects ?? []).filter((p) => !data!.projects.some((r) => r.project!.id === p.id));
  return (
    <>
      <div>
        <h1>Google Sheets registers</h1>
        <div className="sub">DataHub writes a copy of its registers (projects, access, files and the audit log) into Google Sheets. The sheets are for reading: anything changed there is overwritten.</div>
      </div>
      <Status error={d.error} loading={d.loading && !data} />
      {data && (
        <>
          {data.google_ready
            ? <div className="card pad stack">{data.service_account_email && <ShareStep email={data.service_account_email} />}<div>Do this for each register sheet, then paste its link below.</div><div className="small">Registers with changes are written again every few minutes, and all of them once a day. File contents are never written, only names and details.</div></div>
            : <div className="banner">Google Sheets is not connected on this site yet. Add the Google service account (GOOGLE_SERVICE_ACCOUNT_JSON) on the hosting service first. You can save sheet links now; writing starts once Google is connected.</div>}
          <div className="card pad stack">
            <h2>Company-wide register</h2>
            <div className="small">Every project. Share this sheet only with people who may see all projects, because whoever can open the sheet can read all of it.</div>
            <div className="row">
              <input type="text" style={{ flex: "1 1 320px" }} aria-label="Link to the company-wide sheet" placeholder={data.company ? data.company.sheet_url : "Link to an empty Google Sheet"} value={company} onChange={(e) => setCompany(e.target.value)} />
              <button className="btn pri" disabled={busy || !company.trim()} onClick={() => act(() => api("/admin/registers", { method: "PUT", json: { sheet_url: company } }), "Saved").then(() => setCompany(""))}>{data.company ? "Change sheet" : "Connect sheet"}</button>
            </div>
          </div>
          <div className="card pad stack">
            <h2>Register for one project</h2>
            <div className="small">Holds that project only, so it can be shared with the project's own team. Use a separate sheet for each register.</div>
            <div className="row">
              <select aria-label="Project" value={add.project_id} onChange={(e) => setAdd({ ...add, project_id: e.target.value })}>
                <option value="">Choose a project…</option>
                {free.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
              <input type="text" style={{ flex: "1 1 280px" }} aria-label="Link to the project's sheet" placeholder="Link to an empty Google Sheet" value={add.sheet_url} onChange={(e) => setAdd({ ...add, sheet_url: e.target.value })} />
              <button className="btn" disabled={busy || !add.project_id || !add.sheet_url.trim()} onClick={() => act(() => api("/admin/registers", { method: "PUT", json: add }), "Saved").then(() => setAdd({ project_id: "", sheet_url: "" }))}>Connect sheet</button>
            </div>
          </div>
          {(data.company || data.projects.length > 0) && (
            <div className="card scroll">
              <table>
                <thead><tr><th>Register</th><th>State</th><th>Last written</th><th></th></tr></thead>
                <tbody>
                  {data.company && row(data.company, "Company-wide")}
                  {data.projects.map((r) => row(r, r.project!.name))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
