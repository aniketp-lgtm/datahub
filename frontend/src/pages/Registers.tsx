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
        <div className="sub">A live copy of DataHub’s records in Google Sheets, so someone can check who has access to what without signing in here. It is optional.</div>
      </div>
      <div className="card pad stack" style={{ gap: 12 }}>
        <h2>What gets written</h2>
        <div className="small">Each register sheet gets these tabs:</div>
        <dl className="reg-tabs">
          <dt>Projects</dt><dd>Group, status, managers, and how many people and files each project has.</dd>
          <dt>Access</dt><dd>Who can get into each project, at what level, who gave it and when. Includes email addresses.</dd>
          <dt>Files</dt><dd>Name, folder, type, size, version, who uploaded it, dates and tags.</dd>
          <dt>Audit log</dt><dd>The latest 5,000 actions: who did what, and when.</dd>
          <dt>About</dt><dd>When the sheet was last written.</dd>
        </dl>
        <div className="small">What is <strong>inside</strong> your files is never written, only their names and details.</div>
        <h2>How it works</h2>
        <ol className="reg-steps">
          <li>Make an empty Google Sheet. Use a separate one for each register.</li>
          <li>Share it with the DataHub address below, as an <strong>Editor</strong>.</li>
          <li>Paste its link under “Company-wide register” or “Register for one project” and press <strong>Connect sheet</strong>.</li>
          <li>DataHub keeps it up to date: changes every few minutes, and everything once a day.</li>
        </ol>
        <div className="banner">It only goes one way. Anything typed into the sheet is overwritten and changes nothing in DataHub. Anyone who can open the sheet can read all of it, whatever their access here, so share it with care.</div>
      </div>
      <Status error={d.error} loading={d.loading && !data} />
      {data && (
        <>
          {data.google_ready
            ? <div className="card pad stack">{data.service_account_email && <ShareStep email={data.service_account_email} title="The DataHub address (for step 2)" />}<div className="small">Do this for each register sheet, then paste its link below.</div></div>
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
