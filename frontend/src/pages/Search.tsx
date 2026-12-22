import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, Project } from "../api";
import { Status, useLoad } from "../ctx";
import { Icon } from "../ui";

type Facet = { name: string; label: string; type: string; unit: string; min: number | null; max: number | null; key: boolean; options: { value: string; count: number }[] };
type Result = { file_id: string; file: string; sheet: string; row: number; values: Record<string, string> };
type Found = {
  model: { version_no: number } | null; project: { id: string; name: string; can_manage: boolean };
  facets: Facet[]; columns: string[]; labels: Record<string, string>; total: number; records_searched: number; page: number; page_size: number; results: Result[];
  files: { searched: number; unreadable: { id: string; name: string }[]; needs_review: { id: string; name: string }[]; not_checked: number; too_many: number };
};
type Filters = Record<string, any>;

const isOn = (f: Facet, w: any) => !!w && (f.type === "choice" ? w.any?.length > 0 : f.type === "number" || f.type === "integer" ? w.min != null || w.max != null
  : f.type === "date" ? !!(w.from || w.to) : f.type === "yes/no" ? w.is === "yes" || w.is === "no" : !!w.contains?.trim());

function chips(facets: Facet[], filters: Filters): { key: string; facet: string; text: string; value?: string }[] {
  const out: { key: string; facet: string; text: string; value?: string }[] = [];
  for (const f of facets) {
    const w = filters[f.name];
    if (!isOn(f, w)) continue;
    if (f.type === "choice") w.any.forEach((v: string) => out.push({ key: f.name + v, facet: f.name, value: v, text: `${f.label}: ${v}` }));
    else if (f.type === "number" || f.type === "integer") out.push({ key: f.name, facet: f.name, text: `${f.label}: ${w.min ?? "any"} – ${w.max ?? "any"}${f.unit ? " " + f.unit : ""}` });
    else if (f.type === "date") out.push({ key: f.name, facet: f.name, text: `${f.label}: ${w.from || "any"} → ${w.to || "any"}` });
    else if (f.type === "yes/no") out.push({ key: f.name, facet: f.name, text: `${f.label}: ${w.is}` });
    else out.push({ key: f.name, facet: f.name, text: `${f.label} contains “${w.contains.trim()}”` });
  }
  return out;
}

function FacetBox({ f, w, set, first }: { f: Facet; w: any; set: (v: any) => void; first: boolean }) {
  const [open, setOpen] = useState(first || f.key || isOn(f, w));
  const on = isOn(f, w);
  const num = (v: string) => (v === "" ? null : Number(v));
  return (
    <div className="facet">
      <button type="button" className="facet-h" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span>{f.label}{f.unit && <span className="small"> ({f.unit})</span>}</span>{on && <span className="dot" aria-label="filter on" />}<Icon name="chevron" size={14} />
      </button>
      {open && (
        <div className="facet-b">
          {f.type === "choice" && f.options.map((o) => {
            const checked = !!w?.any?.includes(o.value);
            return (
              <label key={o.value} className="opt">
                <input type="checkbox" checked={checked} onChange={() => { const cur: string[] = w?.any ?? []; set({ any: checked ? cur.filter((x) => x !== o.value) : [...cur, o.value] }); }} />
                <span>{o.value}</span><span className="small num">{o.count}</span>
              </label>
            );
          })}
          {(f.type === "number" || f.type === "integer") && (
            <div className="row">
              <input type="number" aria-label={`${f.label}, from`} placeholder={f.min != null ? `from ${f.min}` : "from"} value={w?.min ?? ""} onChange={(e) => set({ ...w, min: num(e.target.value) })} />
              <input type="number" aria-label={`${f.label}, to`} placeholder={f.max != null ? `to ${f.max}` : "to"} value={w?.max ?? ""} onChange={(e) => set({ ...w, max: num(e.target.value) })} />
            </div>
          )}
          {f.type === "date" && (
            <div className="row">
              <input type="date" aria-label={`${f.label}, from`} value={w?.from ?? ""} onChange={(e) => set({ ...w, from: e.target.value })} />
              <input type="date" aria-label={`${f.label}, to`} value={w?.to ?? ""} onChange={(e) => set({ ...w, to: e.target.value })} />
            </div>
          )}
          {f.type === "yes/no" && (
            <div className="row">{["any", "yes", "no"].map((v) => <button key={v} type="button" className={"chip" + ((w?.is ?? "any") === v ? " on" : "")} onClick={() => set({ is: v })}>{v === "any" ? "Any" : v === "yes" ? "Yes" : "No"}</button>)}</div>
          )}
          {f.type === "text" && <input type="search" aria-label={`${f.label} contains`} placeholder="Contains…" value={w?.contains ?? ""} onChange={(e) => set({ contains: e.target.value })} />}
        </div>
      )}
    </div>
  );
}

export default function Search() {
  const [params, setParams] = useSearchParams();
  const projects = useLoad<Project[]>(() => api("/projects"), []);
  const pid = params.get("project") || "";
  const [q, setQ] = useState("");
  const [filters, setFilters] = useState<Filters>({});
  const [page, setPage] = useState(1);
  const [found, setFound] = useState<Found | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [panel, setPanel] = useState(false);

  useEffect(() => { if (!pid && projects.data?.length) setParams({ project: (projects.data.find((p) => p.model_version) ?? projects.data[0]).id }, { replace: true }); }, [pid, projects.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setFilters({}); setQ(""); setPage(1); setFound(null); }, [pid]);
  const sent = useMemo(() => JSON.stringify({ q, filters, page }), [q, filters, page]);
  useEffect(() => {
    if (!pid) return;
    let live = true;
    setBusy(true);
    const t = setTimeout(() => {
      api<Found>(`/projects/${pid}/records`, { method: "POST", json: { q, filters, page } })
        .then((d) => { if (live) { setFound(d); setError(""); } })
        .catch((e) => live && setError(e.message)).finally(() => live && setBusy(false));
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [pid, sent]); // eslint-disable-line react-hooks/exhaustive-deps

  const project = projects.data?.find((p) => p.id === pid);
  const facets = found?.facets ?? [];
  const list = chips(facets, filters);
  const setOne = (name: string, v: any) => { setFilters({ ...filters, [name]: v }); setPage(1); };
  const remove = (c: { facet: string; value?: string }) => {
    const w = filters[c.facet];
    setOne(c.facet, c.value !== undefined ? { any: w.any.filter((x: string) => x !== c.value) } : {});
  };
  const clear = () => { setFilters({}); setQ(""); setPage(1); };
  const pages = found ? Math.max(1, Math.ceil(found.total / found.page_size)) : 1;

  return (
    <>
      <div className="row between">
        <div><h1>Search records</h1><div className="sub">Find rows inside a project’s spreadsheets using the filters from its client model.</div></div>
        <label className="field" style={{ minWidth: 240 }}>Project
          <select value={pid} onChange={(e) => setParams({ project: e.target.value })}>
            {(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}{p.model_version ? "" : " (no model)"}</option>)}
          </select>
        </label>
      </div>
      <Status error={projects.error || error} loading={(projects.loading && !projects.data) || (!found && busy)} />
      {projects.data && projects.data.length === 0 && <div className="card empty">You do not have access to any project yet.</div>}

      {found && found.model === null && (
        <div className="card empty stack">
          <div><strong>{found.project.name} has no client model yet.</strong></div>
          <div>The filters on this page come from the project’s client model, so there is nothing to filter until one is uploaded.</div>
          <div><Link className="btn pri" to={`/projects/${pid}/model`}>{found.project.can_manage ? "Upload the client model" : "See the client model page"}</Link></div>
          {!found.project.can_manage && <div className="small">Ask a project manager of this project to upload it.</div>}
        </div>
      )}

      {found && found.model && (
        <>
          <div className="row">
            <input type="search" className="grow" aria-label="Search all columns" placeholder="Search every column of every record…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
            <button type="button" className="btn sn-toggle" onClick={() => setPanel(!panel)} aria-expanded={panel}>Filters{list.length > 0 ? ` (${list.length})` : ""}</button>
          </div>
          {(list.length > 0 || q) && (
            <div className="row chips" aria-label="Active filters">
              {q && <button type="button" className="chip on" onClick={() => setQ("")}>“{q}” <Icon name="cross" size={12} /></button>}
              {list.map((c) => <button key={c.key} type="button" className="chip on" aria-label={`Remove ${c.text}`} onClick={() => remove(c)}>{c.text} <Icon name="cross" size={12} /></button>)}
              <button type="button" className="btn ghost" onClick={clear}>Clear all</button>
            </div>
          )}
          <div className="sn">
            <aside className={"sn-panel card" + (panel ? " open" : "")} aria-label="Filters from the client model">
              <div className="small" style={{ padding: "10px 12px" }}>From client model v{found.model.version_no}</div>
              {facets.map((f, i) => <FacetBox key={f.name} first={i < 4} f={f} w={filters[f.name]} set={(v) => setOne(f.name, v)} />)}
            </aside>
            <section className="stack" aria-live="polite">
              <div className="small">{found.total.toLocaleString()} {found.total === 1 ? "record" : "records"} match · searched {found.records_searched.toLocaleString()} rows in {found.files.searched} {found.files.searched === 1 ? "spreadsheet" : "spreadsheets"}{busy && " · updating…"}</div>
              {found.files.needs_review.length > 0 && <div className="banner">{found.files.needs_review.length} {found.files.needs_review.length === 1 ? "spreadsheet has" : "spreadsheets have"} columns waiting for approval or with no match; they cannot be filtered until you approve them. Open the file to do that. {found.files.needs_review.slice(0, 3).map((f, i) => <span key={f.id}>{i ? ", " : " "}<Link to={`/files/${f.id}`}>{f.name}</Link></span>)}{found.files.needs_review.length > 3 && " …"}</div>}
              {found.files.unreadable.length > 0 && <div className="banner">{found.files.unreadable.length} {found.files.unreadable.length === 1 ? "spreadsheet" : "spreadsheets"} could not be read from storage, so {found.files.unreadable.length === 1 ? "it is" : "they are"} left out: {found.files.unreadable.slice(0, 3).map((f) => f.name).join(", ")}. On this test setup files are cleared whenever the service restarts or redeploys; upload {found.files.unreadable.length === 1 ? "it" : "them"} again.</div>}
              {found.files.too_many > 0 && <div className="banner">Only the {found.files.searched} most recently changed spreadsheets are searched; {found.files.too_many} older {found.files.too_many === 1 ? "one is" : "ones are"} left out.</div>}
              {found.total === 0 ? <div className="card empty">{found.files.searched === 0 ? "No spreadsheets in this project are matched to the model yet. Upload spreadsheets, or open one to match its columns." : "No records match. Remove a filter to widen the search."}</div> : (
                <div className="card scroll"><table>
                  <thead><tr>{found.columns.map((c) => <th key={c}>{found.labels[c]}</th>)}<th>Found in</th></tr></thead>
                  <tbody>{found.results.map((r) => (
                    <tr key={r.file_id + r.sheet + r.row}>
                      {found.columns.map((c) => <td key={c}>{r.values[c]}</td>)}
                      <td><Link to={`/files/${r.file_id}`}>{r.file}</Link><div className="small">{r.sheet} · row {r.row}</div></td>
                    </tr>))}
                  </tbody>
                </table></div>
              )}
              {pages > 1 && (
                <div className="row between">
                  <button className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
                  <span className="small">Page {page} of {pages}</span>
                  <button className="btn" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
                </div>
              )}
            </section>
          </div>
        </>
      )}
      {project && !project.model_version && found?.model === undefined && null}
    </>
  );
}
