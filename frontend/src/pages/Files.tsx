import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, day, FileRow, Project, query, size } from "../api";
import { Status, TypeTag, useApp, useLoad } from "../ctx";

const TYPES = [["spreadsheet", "Spreadsheets"], ["presentation", "Presentations"], ["pdf", "PDF"], ["word", "Word"], ["audio", "Audio"]];
const SIZES: Record<string, [number | "", number | ""]> = { "": ["", ""], small: ["", 1048576], medium: [1048576, 52428800], large: [52428800, ""] };
const blank = { q: "", type: "", uploader_id: "", tag: "", date_from: "", date_to: "", size: "", sort: "uploaded", order: "desc" };

/** Shows [[matched words]] from the server as highlights. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/\[\[|\]\]/);
  return <div className="snippet">…{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}…</div>;
}

export default function Files() {
  const { projectId } = useParams();
  const { toast, config } = useApp();
  const [f, setF] = useState(blank);
  const [q, setQ] = useState(""); // typed text, applied after a short pause
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState("");
  const [over, setOver] = useState(false);
  const [tags, setTags] = useState("");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => { setF(blank); setQ(""); setPage(1); }, [projectId]);
  useEffect(() => {
    const t = window.setTimeout(() => { setF((cur) => (cur.q === q ? cur : { ...cur, q })); setPage(1); }, 300);
    return () => window.clearTimeout(t);
  }, [q]);

  const project = useLoad<Project | null>(() => (projectId ? api(`/projects/${projectId}`) : Promise.resolve(null)), [projectId]);
  const facets = useLoad<{ uploaders: { id: string; name: string }[]; tags: string[] }>(() => api("/files/facets" + query({ project_id: projectId })), [projectId]);
  const [min_size, max_size] = SIZES[f.size];
  const list = useLoad<{ items: FileRow[]; total: number; page_size: number }>(
    () => api("/files" + query({ project_id: projectId, q: f.q, type: f.type, uploader_id: f.uploader_id, tag: f.tag, date_from: f.date_from, date_to: f.date_to, min_size, max_size, sort: f.sort, order: f.order, page })),
    [projectId, f, page]
  );
  // While something is still processing, check again every few seconds.
  const processing = (list.data?.items ?? []).some((i) => i.status === "processing");
  useEffect(() => {
    if (!processing) return;
    const t = window.setInterval(list.reload, 3000);
    return () => window.clearInterval(t);
  }, [processing, list.reload]);

  const set = (patch: Partial<typeof blank>) => { setF({ ...f, ...patch }); setPage(1); };
  const filtered = JSON.stringify({ ...f, sort: "", order: "" }) !== JSON.stringify({ ...blank, sort: "", order: "" });

  const upload = async (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      if (file.size > config.max_upload_mb * 1024 * 1024) { toast(`${file.name} is larger than ${config.max_upload_mb} MB`); continue; }
      setBusy(`Uploading ${file.name}…`);
      const form = new FormData();
      form.append("file", file);
      form.append("tags", tags);
      try {
        await api(`/projects/${projectId}/files`, { method: "POST", form });
        toast(`${file.name} uploaded`);
      } catch (err) {
        toast(`${file.name}: ${(err as ApiError).message}`);
      }
    }
    setBusy("");
    setTags("");
    if (input.current) input.current.value = "";
    list.reload(); facets.reload(); project.reload();
  };
  const onDrop = (e: DragEvent) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); };
  const download = async (file: FileRow) => {
    try {
      const { url } = await api(`/files/${file.id}/download`);
      window.location.assign(url);
    } catch (err: any) { toast(err.message); }
  };

  if (projectId && project.error) return <div className="card empty">This project was not found, or you do not have access to it. <Link to="/">Back to projects</Link></div>;
  const p = project.data;
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / (list.data?.page_size ?? 25)));

  return (
    <>
      <div className="row between">
        <div>
          <h1>{projectId ? p?.name ?? "…" : "All files"}</h1>
          <div className="sub">{projectId ? (p ? `${p.group.name} · your access: ${p.my_role}` : "") : "Every file in the projects you can see."}</div>
        </div>
        {p && p.my_level >= 2 && <Link className="btn" to={`/access?project=${p.id}`}>Manage access</Link>}
      </div>

      {p && p.can_upload && !p.archived && (
        <div className={"drop row between" + (over ? " over" : "")} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
          <div>
            <strong>{busy || "Drop files here to upload"}</strong>
            <div className="small">Spreadsheets (xlsx, csv), presentations (pptx), PDF, Word (docx), audio (mp3, wav, m4a). Up to {config.max_upload_mb} MB each.</div>
          </div>
          <div className="row">
            <input type="text" aria-label="Tags for the upload" placeholder="Tags, comma separated" value={tags} onChange={(e) => setTags(e.target.value)} />
            <input ref={input} type="file" multiple hidden onChange={(e: ChangeEvent<HTMLInputElement>) => e.target.files && upload(e.target.files)} />
            <button className="btn pri" disabled={!!busy} onClick={() => input.current?.click()}>Choose files</button>
          </div>
        </div>
      )}
      {p && !p.can_upload && <div className="lock">You have view-only access to this project.</div>}

      <div className="card pad stack">
        <div className="row">
          <input type="search" style={{ flex: "1 1 260px" }} aria-label="Search" placeholder="Search by name or by words inside the files" value={q} onChange={(e) => setQ(e.target.value)} />
          <label className="field">Sort by
            <select value={f.sort} onChange={(e) => set({ sort: e.target.value })}>
              <option value="uploaded">Date uploaded</option>
              <option value="modified">Last modified</option>
              <option value="name">Name</option>
              <option value="size">Size</option>
              <option value="type">Type</option>
              {f.q && <option value="relevance">Best match</option>}
            </select>
          </label>
          <label className="field">Order
            <select value={f.order} onChange={(e) => set({ order: e.target.value })} disabled={f.sort === "relevance"}>
              <option value="desc">{f.sort === "name" || f.sort === "type" ? "Z to A" : f.sort === "size" ? "Largest first" : "Newest first"}</option>
              <option value="asc">{f.sort === "name" || f.sort === "type" ? "A to Z" : f.sort === "size" ? "Smallest first" : "Oldest first"}</option>
            </select>
          </label>
        </div>
        <div className="row" role="group" aria-label="File type">
          <button className={"chip" + (f.type === "" ? " on" : "")} onClick={() => set({ type: "" })}>All types</button>
          {TYPES.map(([v, label]) => <button key={v} className={"chip" + (f.type === v ? " on" : "")} onClick={() => set({ type: f.type === v ? "" : v })}>{label}</button>)}
        </div>
        <div className="row">
          <label className="field">Uploaded by
            <select value={f.uploader_id} onChange={(e) => set({ uploader_id: e.target.value })}>
              <option value="">Anyone</option>
              {(facets.data?.uploaders ?? []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </select>
          </label>
          <label className="field">Tag
            <select value={f.tag} onChange={(e) => set({ tag: e.target.value })}>
              <option value="">Any</option>
              {(facets.data?.tags ?? []).map((t) => <option key={t}>{t}</option>)}
            </select>
          </label>
          <label className="field">Size
            <select value={f.size} onChange={(e) => set({ size: e.target.value })}>
              <option value="">Any</option>
              <option value="small">Under 1 MB</option>
              <option value="medium">1 to 50 MB</option>
              <option value="large">Over 50 MB</option>
            </select>
          </label>
          <label className="field">From<input type="date" value={f.date_from} onChange={(e) => set({ date_from: e.target.value })} /></label>
          <label className="field">To<input type="date" value={f.date_to} onChange={(e) => set({ date_to: e.target.value })} /></label>
          {filtered && <button className="btn sm" style={{ alignSelf: "flex-end" }} onClick={() => { setF({ ...blank, sort: f.sort, order: f.order }); setQ(""); setPage(1); }}>Clear filters</button>}
        </div>
      </div>

      <Status error={list.error} loading={list.loading && !list.data} />
      {list.data && (
        <div className="card scroll">
          {list.data.items.length === 0 ? (
            <div className="empty">{filtered ? "No files match these filters." : "No files here yet."}</div>
          ) : (
            <table>
              <thead><tr><th>Name</th>{!projectId && <th>Project</th>}<th>Uploaded by</th><th>Uploaded</th><th>Size</th><th></th></tr></thead>
              <tbody>
                {list.data.items.map((file) => (
                  <tr key={file.id}>
                    <th scope="row">
                      <div className="row" style={{ flexWrap: "nowrap" }}>
                        <TypeTag type={file.file_type} />
                        <div style={{ minWidth: 0 }}>
                          <Link className="linkish" to={`/files/${file.id}`}>{file.name}</Link>
                          {file.status === "processing" && <> <span className="pill warn">Processing</span></>}
                          {file.status === "rejected" && <> <span className="pill bad">Rejected</span></>}
                          {file.current_version > 1 && <span className="small"> · v{file.current_version}</span>}
                          {file.tags.length > 0 && <div className="small">{file.tags.join(" · ")}</div>}
                          {file.snippet && <Snippet text={file.snippet} />}
                        </div>
                      </div>
                    </th>
                    {!projectId && <td><Link to={`/projects/${file.project.id}`}>{file.project.name}</Link></td>}
                    <td>{file.uploader.name}</td>
                    <td className="num">{day(file.uploaded_at)}</td>
                    <td className="num">{size(file.size_bytes)}</td>
                    <td><button className="btn sm" disabled={file.status !== "ready"} onClick={() => download(file)}>Download</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      {list.data && total > 0 && (
        <div className="row between">
          <div className="small num">{total} {total === 1 ? "file" : "files"}</div>
          {pages > 1 && (
            <div className="row">
              <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
              <span className="small num">Page {page} of {pages}</span>
              <button className="btn sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
            </div>
          )}
        </div>
      )}
    </>
  );
}
