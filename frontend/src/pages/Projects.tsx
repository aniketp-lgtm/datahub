import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api, Project, size } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import ProjectMenu from "../ProjectMenu";

export default function Projects() {
  const { me, toast } = useApp();
  const projects = useLoad<Project[]>(() => api("/projects"), []);
  const groups = useLoad<{ id: string; name: string }[]>(() => api("/projects/groups"), []);
  const requestable = useLoad<{ id: string; name: string; pending: boolean }[]>(() => api("/projects/requestable"), []);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: "", description: "", group_id: "" });
  const [req, setReq] = useState({ project_id: "", level: "view" });
  const [error, setError] = useState("");
  const canCreate = me.system_role !== "user" && (groups.data?.length ?? 0) > 0;

  const create = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api("/projects", { method: "POST", json: { ...form, group_id: form.group_id || groups.data![0].id } });
      toast(`Project “${form.name}” created`);
      setCreating(false);
      setForm({ name: "", description: "", group_id: "" });
      setError("");
      projects.reload();
    } catch (err: any) {
      setError(err.message);
    }
  };
  const request = async (e: FormEvent) => {
    e.preventDefault();
    if (!req.project_id) return;
    try {
      await api("/access-requests", { method: "POST", json: req });
      toast("Request sent. You will see the project here once it is approved.");
      setReq({ project_id: "", level: "view" });
      requestable.reload();
    } catch (err: any) {
      toast(err.message);
    }
  };
  const open = (requestable.data ?? []).filter((r) => !r.pending);
  const waiting = (requestable.data ?? []).filter((r) => r.pending);

  return (
    <>
      <div className="row between">
        <div>
          <h1>Projects</h1>
          <div className="sub">You see only the projects you have access to.</div>
        </div>
        {canCreate && <button className="btn pri" onClick={() => setCreating(!creating)}>New project</button>}
      </div>
      {creating && (
        <form className="card pad stack" onSubmit={create}>
          <h2>New project</h2>
          {error && <div className="error" role="alert">{error}</div>}
          <div className="row">
            <label className="field">Name<input type="text" required maxLength={200} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field">Group
              <select value={form.group_id} onChange={(e) => setForm({ ...form, group_id: e.target.value })}>
                {groups.data!.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
              </select>
            </label>
            <label className="field" style={{ flex: "1 1 240px" }}>Description<input type="text" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
          </div>
          <div className="row"><button className="btn pri">Create project</button><button type="button" className="btn" onClick={() => setCreating(false)}>Cancel</button></div>
        </form>
      )}
      <Status error={projects.error} loading={projects.loading && !projects.data} />
      {projects.data && projects.data.length === 0 && (
        <div className="card empty">
          {me.system_role === "admin" ? "No projects yet. Create a group under Users and groups, then a project here." : "You do not have access to any project yet. Request access below."}
        </div>
      )}
      <div className="grid">
        {(projects.data ?? []).map((p) => (
          <div key={p.id} className="pwrap">
          <Link to={`/projects/${p.id}`} className="card pad pcard">
            <div className="row between" style={{ flexWrap: "nowrap", alignItems: "flex-start", paddingRight: 30 }}>
              <h2>{p.name}</h2>
              <span className={"pill" + (p.my_level >= 2 ? " dark" : p.my_role === "Upload" ? " good" : " grey")}>{p.my_role}</span>
            </div>
            <div className="small">{p.group.name}{p.archived ? " · Archived" : ""}{p.pinned ? " · Pinned" : ""}</div>
            {p.description && <div className="desc">{p.description}</div>}
            <div className="meta num">{p.file_count} {p.file_count === 1 ? "file" : "files"} · {size(p.total_bytes)} · {p.member_count} {p.member_count === 1 ? "member" : "members"}</div>
          </Link>
          <ProjectMenu p={p} onChanged={projects.reload} />
          </div>
        ))}
      </div>
      {me.system_role !== "admin" && (open.length > 0 || waiting.length > 0) && (
        <div className="card pad stack">
          <h2>Request access</h2>
          <div className="small">Your request goes to the people who manage the project. Until it is approved you cannot see anything inside it.</div>
          {open.length > 0 && (
            <form className="row" onSubmit={request}>
              <select aria-label="Project" value={req.project_id} onChange={(e) => setReq({ ...req, project_id: e.target.value })}>
                <option value="">Choose a project…</option>
                {open.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <select aria-label="Access level" value={req.level} onChange={(e) => setReq({ ...req, level: e.target.value })}>
                <option value="view">View</option>
                <option value="upload">Upload</option>
              </select>
              <button className="btn pri" disabled={!req.project_id}>Send request</button>
            </form>
          )}
          {waiting.length > 0 && <div className="small">Waiting for a decision: {waiting.map((r) => r.name).join(", ")}</div>}
        </div>
      )}
    </>
  );
}
