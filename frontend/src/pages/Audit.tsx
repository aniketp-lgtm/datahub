import { useState } from "react";
import { api, Project, query, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import { FilterToggle } from "../ui";

type Row = { id: number; at: string; user: string; action: string; project: string | null; detail: string };

export default function Audit() {
  const { me } = useApp();
  const [f, setF] = useState({ project_id: "", action: "", date_from: "", date_to: "" });
  const [page, setPage] = useState(1);
  const [showFilters, setShowFilters] = useState(false); // phones only
  const fold = "fold" + (showFilters ? " open" : "");
  const projects = useLoad<Project[]>(() => api("/projects"), []);
  const log = useLoad<{ items: Row[]; total: number; page_size: number }>(() => api("/audit" + query({ ...f, page })), [f, page]);
  const set = (patch: Partial<typeof f>) => { setF({ ...f, ...patch }); setPage(1); };
  const pages = Math.max(1, Math.ceil((log.data?.total ?? 0) / (log.data?.page_size ?? 50)));
  return (
    <>
      <div>
        <h1>Audit log</h1>
        <div className="sub">{me.system_role === "admin" ? "Everything that happened, including refused attempts." : "Activity in the projects you manage, including refused attempts."} Entries cannot be edited or removed.</div>
      </div>
      <div className="card pad row">
        <FilterToggle open={showFilters} active={Object.values(f).some(Boolean)} onToggle={() => setShowFilters(!showFilters)} label="Filters" />
        <label className={fold + " field"}>Project
          <select value={f.project_id} onChange={(e) => set({ project_id: e.target.value })}>
            <option value="">All</option>
            {(projects.data ?? []).filter((p) => p.my_level >= 2).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className={fold + " field"}>Action contains<input type="text" placeholder="e.g. download, refused" value={f.action} onChange={(e) => set({ action: e.target.value })} /></label>
        <label className={fold + " field"}>From<input type="date" value={f.date_from} onChange={(e) => set({ date_from: e.target.value })} /></label>
        <label className={fold + " field"}>To<input type="date" value={f.date_to} onChange={(e) => set({ date_to: e.target.value })} /></label>
      </div>
      <Status error={log.error} loading={log.loading && !log.data} />
      {log.data && (
        <div className="card scroll">
          {log.data.items.length === 0 ? <div className="empty">Nothing recorded for these filters.</div> : (
            <table>
              <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Project</th><th>Detail</th></tr></thead>
              <tbody>
                {log.data.items.map((r) => (
                  <tr key={r.id}>
                    <td className="num">{when(r.at)}</td><td>{r.user}</td>
                    <td>{r.action.startsWith("Refused") ? <span className="pill bad">{r.action}</span> : r.action}</td>
                    <td>{r.project ?? ""}</td><td style={{ overflowWrap: "anywhere" }}>{r.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      {pages > 1 && (
        <div className="row">
          <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Newer</button>
          <span className="small num">Page {page} of {pages}</span>
          <button className="btn sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Older</button>
        </div>
      )}
    </>
  );
}
