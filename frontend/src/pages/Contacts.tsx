import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, query } from "../api";
import { Status, useLoad } from "../ctx";
import { FilterToggle } from "../ui";

type Source = { project: { id: string; name: string }; file: { id: string; name: string }; sheet: string; row: number };
type Contact = { key: string; name: string; email: string; phone: string; company: string; title: string; location: string; sources: Source[]; also: Record<string, string[]> };
type Result = { total: number; page_size: number; items: Contact[]; facets: { projects: { id: string; name: string }[]; companies: string[] } };

const START = { project_id: "", company: "", has: "", shared: false, sort: "name", order: "asc" };

function Cell({ value, also }: { value: string; also?: string[] }) {
  return (
    <td>
      {value || <span className="small">—</span>}
      {also && also.length > 0 && <div className="small">also: {also.join("; ")}</div>}
    </td>
  );
}

export default function Contacts() {
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [f, setF] = useState(START);
  const [page, setPage] = useState(1);
  const [showFilters, setShowFilters] = useState(false); // phones only
  useEffect(() => {
    const t = window.setTimeout(() => { setSearch(q.trim()); setPage(1); }, 300);
    return () => window.clearTimeout(t);
  }, [q]);
  const set = (patch: Partial<typeof START>) => { setF({ ...f, ...patch }); setPage(1); };
  const list = useLoad<Result>(() => api("/contacts" + query({ q: search, ...f, shared: f.shared || "", page })), [search, f, page]);
  const d = list.data;
  const pages = Math.max(1, Math.ceil((d?.total ?? 0) / (d?.page_size ?? 50)));
  const filtered = !!search || f.project_id !== "" || f.company !== "" || f.has !== "" || f.shared;
  const byProject = (c: Contact) => {
    const groups = new Map<string, { name: string; files: Source[] }>();
    for (const s of c.sources) {
      if (!groups.has(s.project.id)) groups.set(s.project.id, { name: s.project.name, files: [] });
      groups.get(s.project.id)!.files.push(s);
    }
    return [...groups.entries()];
  };

  const fold = "fold" + (showFilters ? " open" : "");

  return (
    <>
      <div>
        <h1>Common contacts</h1>
        <div className="sub">People found in the spreadsheets of the projects you have access to. A sheet is read as a contact list when it has a name column and an email or phone column.</div>
      </div>
      <div className="card pad stack">
        <div className="row">
          <input type="search" style={{ flex: "1 1 260px" }} aria-label="Search contacts" placeholder="Search by name, company, job title, place, email or phone" value={q} onChange={(e) => setQ(e.target.value)} />
          <FilterToggle open={showFilters} active={f.project_id !== "" || f.company !== "" || f.has !== "" || f.shared} onToggle={() => setShowFilters(!showFilters)} />
          <label className={fold + " field"}>Sort by
            <select value={f.sort} onChange={(e) => set({ sort: e.target.value, order: e.target.value === "recent" || e.target.value === "projects" ? "desc" : "asc" })}>
              <option value="name">Name</option>
              <option value="company">Company</option>
              <option value="location">Place</option>
              <option value="projects">Number of projects</option>
              <option value="recent">Recently added</option>
            </select>
          </label>
          <label className={fold + " field"}>Order
            <select value={f.order} onChange={(e) => set({ order: e.target.value })}>
              <option value="asc">{f.sort === "recent" ? "Oldest first" : f.sort === "projects" ? "Fewest first" : "A to Z"}</option>
              <option value="desc">{f.sort === "recent" ? "Newest first" : f.sort === "projects" ? "Most first" : "Z to A"}</option>
            </select>
          </label>
        </div>
        <div className={fold + " row"}>
          <label className="field">Project
            <select value={f.project_id} onChange={(e) => set({ project_id: e.target.value })}>
              <option value="">All my projects</option>
              {(d?.facets.projects ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <label className="field">Company
            <select value={f.company} onChange={(e) => set({ company: e.target.value })}>
              <option value="">Any company</option>
              {(d?.facets.companies ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label className="field">Details
            <select value={f.has} onChange={(e) => set({ has: e.target.value })}>
              <option value="">Any</option>
              <option value="email">Has an email</option>
              <option value="phone">Has a phone number</option>
            </select>
          </label>
          <button className={"chip" + (f.shared ? " on" : "")} aria-pressed={f.shared} onClick={() => set({ shared: !f.shared })}>In more than one project</button>
          {filtered && <button className="btn sm" onClick={() => { setQ(""); setF(START); setPage(1); }}>Clear filters</button>}
        </div>
      </div>
      <Status error={list.error} loading={list.loading && !d} />
      {d && (
        <div className="card scroll">
          {d.items.length === 0 ? (
            <div className="empty">{filtered ? "No contacts match these filters." : "No contacts yet. Upload a spreadsheet with a name column and an email or phone column to a project, and the people in it appear here."}</div>
          ) : (
            <table>
              <thead><tr><th>Name</th><th>Company</th><th>Job title</th><th>Place</th><th>Email</th><th>Phone</th><th>Found in</th></tr></thead>
              <tbody>
                {d.items.map((c) => (
                  <tr key={c.key}>
                    <th scope="row">{c.name}</th>
                    <Cell value={c.company} also={c.also.company} />
                    <Cell value={c.title} also={c.also.title} />
                    <Cell value={c.location} also={c.also.location} />
                    <td>{c.email ? <a className="linkish" href={`mailto:${c.email}`}>{c.email}</a> : <span className="small">—</span>}</td>
                    <Cell value={c.phone} also={c.also.phone} />
                    <td>
                      {byProject(c).map(([id, g]) => (
                        <div key={id}>
                          <Link className="linkish" to={`/projects/${id}`}>{g.name}</Link>
                          <div className="small">{g.files.map((s, i) => <span key={s.file.id + s.row}>{i > 0 && ", "}<Link to={`/files/${s.file.id}`}>{s.file.name}</Link> row {s.row}</span>)}</div>
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="tablefoot">
            <span className="small num">{d.total} {d.total === 1 ? "contact" : "contacts"}</span>
            {pages > 1 && (
              <div className="row">
                <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="small num">Page {page} of {pages}</span>
                <button className="btn sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
