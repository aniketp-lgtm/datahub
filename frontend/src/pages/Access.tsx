import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, day, Project } from "../api";
import { Status, useApp, useLoad } from "../ctx";

const LEVEL: Record<string, string> = { view: "View", upload: "Upload", project_manager: "Project manager" };
type Member = { user: { id: string; name: string; email: string; department: string; is_active: boolean }; level: string; granted_by: string; granted_at: string; editable: boolean };
type AccessData = { my_level: number; grantable_levels: string[]; managers: { id: string; name: string; email: string }[]; members: Member[] };
type Req = { id: string; project: { id: string; name: string }; level: string; created_at: string; user: { name: string; email: string; department: string } };

export default function Access() {
  const { toast, confirm } = useApp();
  const [params, setParams] = useSearchParams();
  const projects = useLoad<Project[]>(() => api("/projects"), []);
  const manageable = (projects.data ?? []).filter((p) => p.my_level >= 2);
  const projectId = params.get("project") || manageable[0]?.id || "";
  const access = useLoad<AccessData | null>(() => (projectId ? api(`/projects/${projectId}/access`) : Promise.resolve(null)), [projectId]);
  const candidates = useLoad<{ id: string; name: string; email: string }[]>(() => (projectId ? api(`/projects/${projectId}/candidates`) : Promise.resolve([])), [projectId]);
  const requests = useLoad<{ to_decide: Req[] }>(() => api("/access-requests"), []);
  const [add, setAdd] = useState({ user_id: "", level: "view" });
  useEffect(() => setAdd({ user_id: "", level: "view" }), [projectId]);

  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); toast(ok); } catch (err: any) { toast(err.message); }
    access.reload(); candidates.reload(); requests.reload();
  };
  const a = access.data;

  return (
    <>
      <div>
        <h1>Access</h1>
        <div className="sub">You can give access only below your own role, and you cannot change access set by someone above you.</div>
      </div>

      {(requests.data?.to_decide.length ?? 0) > 0 && (
        <div className="card scroll">
          <div className="pad"><h2>Requests waiting for you</h2></div>
          <table>
            <thead><tr><th>Person</th><th>Project</th><th>Asked for</th><th>Date</th><th></th></tr></thead>
            <tbody>
              {requests.data!.to_decide.map((r) => (
                <tr key={r.id}>
                  <th scope="row">{r.user.name}<div className="small">{r.user.email}</div></th>
                  <td>{r.project.name}</td><td>{LEVEL[r.level]}</td><td className="num">{day(r.created_at)}</td>
                  <td><div className="row" style={{ flexWrap: "nowrap" }}>
                    <button className="btn sm ok" onClick={() => act(() => api(`/access-requests/${r.id}/approve`, { method: "POST" }), `${r.user.name} now has ${LEVEL[r.level]} access to ${r.project.name}`)}>Approve</button>
                    <button className="btn sm" onClick={() => act(() => api(`/access-requests/${r.id}/decline`, { method: "POST" }), "Request declined")}>Decline</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Status error={projects.error} loading={projects.loading && !projects.data} />
      {projects.data && manageable.length === 0 && <div className="card empty">You do not manage any project.</div>}
      {manageable.length > 0 && (
        <label className="field" style={{ maxWidth: 360 }}>Project
          <select value={projectId} onChange={(e) => setParams({ project: e.target.value })}>
            {manageable.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.group.name})</option>)}
          </select>
        </label>
      )}
      {a && (
        <>
          <div className="card pad stack">
            <h2>Give access</h2>
            {(candidates.data?.length ?? 0) === 0 ? <div className="small">Everyone you can give access to already has it.</div> : (
              <div className="row">
                <select aria-label="Person" value={add.user_id} onChange={(e) => setAdd({ ...add, user_id: e.target.value })}>
                  <option value="">Choose a person…</option>
                  {candidates.data!.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.email})</option>)}
                </select>
                <select aria-label="Access level" value={add.level} onChange={(e) => setAdd({ ...add, level: e.target.value })}>
                  {a.grantable_levels.map((l) => <option key={l} value={l}>{LEVEL[l]}</option>)}
                </select>
                <button className="btn pri" disabled={!add.user_id} onClick={() => act(() => api(`/projects/${projectId}/access/${add.user_id}`, { method: "PUT", json: { level: add.level } }), "Access granted").then(() => setAdd({ user_id: "", level: "view" }))}>Give access</button>
              </div>
            )}
            {a.grantable_levels.includes("project_manager") && <div className="small">A project has one project manager. Choosing a new one moves the current one to Upload.</div>}
          </div>
          <div className="card scroll">
            <div className="pad"><h2>People with access</h2><div className="small">Administrators see every project{a.managers.length > 0 && <>. Managers of this group: {a.managers.map((m) => m.name).join(", ")}</>}.</div></div>
            {a.members.length === 0 ? <div className="empty">No one has been given access yet.</div> : (
              <table>
                <thead><tr><th>Person</th><th>Access</th><th>Given by</th><th>Date</th><th></th></tr></thead>
                <tbody>
                  {a.members.map((m) => (
                    <tr key={m.user.id}>
                      <th scope="row">{m.user.name}{!m.user.is_active && <> <span className="pill grey">Deactivated</span></>}<div className="small">{m.user.email}</div></th>
                      <td>
                        {m.editable ? (
                          <select aria-label={`Access for ${m.user.name}`} value={m.level} onChange={(e) => act(() => api(`/projects/${projectId}/access/${m.user.id}`, { method: "PUT", json: { level: e.target.value } }), `${m.user.name}: ${LEVEL[e.target.value]}`)}>
                            {Array.from(new Set([...a.grantable_levels, m.level])).map((l) => <option key={l} value={l}>{LEVEL[l]}</option>)}
                          </select>
                        ) : <span className={"pill" + (m.level === "project_manager" ? " dark" : "")}>{LEVEL[m.level]}</span>}
                      </td>
                      <td>{m.granted_by}</td><td className="num">{day(m.granted_at)}</td>
                      <td>{m.editable ? <button className="btn sm danger" onClick={async () => (await confirm("They will no longer see the project or anything in it.", { title: `Remove ${m.user.name}'s access?`, action: "Remove access", danger: true })) && act(() => api(`/projects/${projectId}/access/${m.user.id}`, { method: "DELETE" }), `${m.user.name}'s access removed`)}>Remove</button> : <span className="lock">Locked</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </>
  );
}
