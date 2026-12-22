import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, day, FileRow, Folder, Project, query, size } from "../api";
import { Status, TypeTag, useApp, useLoad } from "../ctx";
import { FilterToggle, Icon } from "../ui";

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
  const { toast, config, confirm, ask } = useApp();
  const [f, setF] = useState(blank);
  const [q, setQ] = useState(""); // typed text, applied after a short pause
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState("");
  const [over, setOver] = useState(false);
  const [showFilters, setShowFilters] = useState(false); // phones only: filters are folded away
  const [tags, setTags] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const [params, setParams] = useSearchParams();
  const folderId = projectId ? params.get("folder") : null;
  // Uploads that stopped because a different file with the same name is already there.
  const [asks, setAsks] = useState<{ file: File; existing: string; canVersion: boolean; message: string }[]>([]);

  useEffect(() => { setF(blank); setQ(""); setPage(1); setAsks([]); }, [projectId]);
  useEffect(() => setPage(1), [folderId]);
  useEffect(() => {
    const t = window.setTimeout(() => { setF((cur) => (cur.q === q ? cur : { ...cur, q })); setPage(1); }, 300);
    return () => window.clearTimeout(t);
  }, [q]);

  const project = useLoad<Project | null>(() => (projectId ? api(`/projects/${projectId}`) : Promise.resolve(null)), [projectId]);
  const facets = useLoad<{ uploaders: { id: string; name: string }[]; tags: string[] }>(() => api("/files/facets" + query({ project_id: projectId })), [projectId]);
  const folders = useLoad<Folder[]>(() => (projectId ? api(`/projects/${projectId}/folders`) : Promise.resolve([])), [projectId]);
  const [min_size, max_size] = SIZES[f.size];
  // Browsing shows one folder at a time; searching looks through the whole project.
  const folderParam = projectId && !f.q ? folderId ?? "root" : "";
  const list = useLoad<{ items: FileRow[]; total: number; page_size: number }>(
    () => api("/files" + query({ project_id: projectId, folder: folderParam, q: f.q, type: f.type, uploader_id: f.uploader_id, tag: f.tag, date_from: f.date_from, date_to: f.date_to, min_size, max_size, sort: f.sort, order: f.order, page })),
    [projectId, f, page, folderParam]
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

  const refresh = () => { list.reload(); facets.reload(); project.reload(); folders.reload(); window.dispatchEvent(new Event("dh-upload")); };
  useEffect(() => {
    const again = () => { list.reload(); project.reload(); };
    window.addEventListener("dh-files-changed", again);
    return () => window.removeEventListener("dh-files-changed", again);
  }, [list.reload, project.reload]);
  const send = async (file: File, onSameName: "ask" | "keep_both") => {
    const form = new FormData();
    form.append("file", file);
    form.append("tags", tags);
    form.append("on_same_name", onSameName);
    if (folderId) form.append("folder_id", folderId);
    try {
      const r = await api(`/projects/${projectId}/files`, { method: "POST", form });
      if (r.id) window.dispatchEvent(new CustomEvent("dh-upload", { detail: { id: r.id, name: file.name } }));
      toast(r.also_in?.length ? `${file.name} uploaded. The same file is also in: ${r.also_in.join(", ")}` : `${file.name} uploaded`);
    } catch (err) {
      const e = err as ApiError;
      if (e.data?.kind === "same_name") setAsks((a) => [...a, { file, existing: e.data.existing_file_id, canVersion: e.data.can_version, message: e.message }]);
      else toast(`${file.name}: ${e.message}`);
    }
  };
  const upload = async (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      if (file.size > config.max_upload_mb * 1024 * 1024) { toast(`${file.name} is larger than ${config.max_upload_mb} MB`); continue; }
      setBusy(`Uploading ${file.name}…`);
      await send(file, "ask");
    }
    setBusy("");
    setTags("");
    if (input.current) input.current.value = "";
    refresh();
  };
  const answer = async (i: number, choice: "version" | "keep" | "skip") => {
    const ask = asks[i];
    setAsks((a) => a.filter((_, n) => n !== i));
    if (choice === "keep") await send(ask.file, "keep_both");
    if (choice === "version") {
      const form = new FormData();
      form.append("file", ask.file);
      try { await api(`/files/${ask.existing}/versions`, { method: "POST", form }); toast(`${ask.file.name} saved as a new version`); }
      catch (err) { toast(`${ask.file.name}: ${(err as ApiError).message}`); }
    }
    refresh();
  };
  const all = folders.data ?? [];
  const current = all.find((x) => x.id === folderId) ?? null;
  const trail: Folder[] = [];
  for (let x = current; x; x = all.find((y) => y.id === x!.parent_id) ?? null) trail.unshift(x);
  const children = all.filter((x) => x.parent_id === (current?.id ?? null));
  const go = (id: string | null) => setParams(id ? { folder: id } : {});
  const folderAct = async (fn: () => Promise<any>, ok: string, after?: () => void) => {
    try { await fn(); toast(ok); after?.(); folders.reload(); } catch (err: any) { toast(err.message); }
  };
  const newFolder = async () => {
    const name = await ask("New folder", "", { label: "Folder name", action: "Create folder" });
    if (name?.trim()) folderAct(() => api(`/projects/${projectId}/folders`, { method: "POST", json: { name, parent_id: current?.id ?? null } }), "Folder created");
  };
  const renameFolder = async () => {
    const name = await ask("Rename folder", current!.name, { label: "Folder name", action: "Rename" });
    if (name?.trim() && name !== current!.name) folderAct(() => api(`/folders/${current!.id}`, { method: "PATCH", json: { name } }), "Folder renamed");
  };
  const deleteFolder = async () => {
    if (await confirm("Only an empty folder can be deleted.", { title: `Delete the folder “${current!.name}”?`, action: "Delete folder", danger: true })) folderAct(() => api(`/folders/${current!.id}`, { method: "DELETE" }), "Folder deleted", () => go(current!.parent_id));
  };
  const linkSheet = async () => {
    const info = await api<{ service_account_email: string | null }>("/sheets/info").catch(() => null);
    const share = info?.service_account_email ? `Link to the sheet. First share it with ${info.service_account_email} as an Editor` : "Link to the sheet";
    const url = await ask("Link a Google Sheet", "", { label: share, action: "Link sheet" });
    if (!url?.trim()) return;
    setBusy("Linking the sheet…");
    try {
      const f = await api(`/projects/${projectId}/sheets`, { method: "POST", json: { url, folder_id: folderId, tags } });
      toast(`${f.name} linked. It stays in Google; DataHub keeps a copy up to date.`);
      setTags("");
    } catch (err: any) { toast(err.message); }
    setBusy("");
    refresh();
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

  const fold = "fold" + (showFilters ? " open" : "");

  return (
    <>
      <div className="row between">
        <div>
          <h1>{projectId ? p?.name ?? "…" : "All files"}</h1>
          <div className="sub">{projectId ? (p ? `${p.group.name} · your access: ${p.my_role}` : "") : "Every file in the projects you can see."}</div>
        </div>
        {p && <div className="row"><Link className="btn" to={`/projects/${p.id}/model`}>Client model</Link>{p.my_level >= 2 && <Link className="btn" to={`/access?project=${p.id}`}>Manage access</Link>}</div>}
      </div>

      {p && !p.model_version && (
        <div className="model-card none">
          <div className="grow"><strong>This project has no client model yet</strong>
            <div className="small">{p.my_level >= 2 ? "Upload the client model first: it sets the filters for searching records, and checks every spreadsheet you add." : "A project manager needs to upload the client model. Until then records cannot be searched by filters."}</div></div>
          <Link className="btn pri" to={`/projects/${p.id}/model`}>{p.my_level >= 2 ? "Upload the client model" : "About the client model"}</Link>
        </div>
      )}
      {p && p.model_version && (
        <div className="model-card">
          <div className="grow"><strong>Client model v{p.model_version}</strong>
            <div className="small">{p.files_to_review > 0 ? `${p.files_to_review} ${p.files_to_review === 1 ? "spreadsheet has" : "spreadsheets have"} columns to match.` : "All spreadsheets are matched to the model."}</div></div>
          <Link className="btn" to={`/search?project=${p.id}`}>Search records</Link>
          <Link className="btn" to={`/projects/${p.id}/model`}>{p.my_level >= 2 ? "Update model" : "View model"}</Link>
        </div>
      )}

      {p && p.can_upload && !p.archived && (
        <div className={"drop row between" + (over ? " over" : "")} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
          <div>
            <strong>{busy || (current ? `Drop files here to upload to “${current.name}”` : "Drop files here to upload")}</strong>
            <div className="small">Spreadsheets (xlsx, csv), presentations (pptx), PDF, Word (docx), audio (mp3, wav, m4a). Up to {config.max_upload_mb} MB each.</div>
          </div>
          <div className="row">
            <input type="text" aria-label="Tags for the upload" placeholder="Tags, comma separated" value={tags} onChange={(e) => setTags(e.target.value)} />
            <input ref={input} type="file" multiple hidden onChange={(e: ChangeEvent<HTMLInputElement>) => e.target.files && upload(e.target.files)} />
            <button className="btn" disabled={!!busy} onClick={linkSheet}>Link a Google Sheet</button>
            <button className="btn pri" disabled={!!busy} onClick={() => input.current?.click()}>Choose files</button>
          </div>
        </div>
      )}
      {p && !p.can_upload && <div className="lock">You have view-only access to this project.</div>}
      {asks.map((ask, i) => (
        <div key={i} className="card pad stack" role="alert">
          <div><strong>{ask.file.name}</strong> was not uploaded yet. {ask.message}</div>
          <div className="row">
            {ask.canVersion && <button className="btn pri" onClick={() => answer(i, "version")}>Save as a new version of it</button>}
            <button className="btn" onClick={() => answer(i, "keep")}>Keep both files</button>
            <button className="btn" onClick={() => answer(i, "skip")}>Skip this upload</button>
            <Link className="btn" to={`/files/${ask.existing}`}>Open the existing file</Link>
          </div>
        </div>
      ))}
      {p && (
        <div className="row between">
          <nav className="row" aria-label="Folder">
            <button className="linkish" onClick={() => go(null)}>{p.name}</button>
            {trail.map((x) => <span key={x.id} className="row" style={{ gap: 10 }}><span className="small">/</span><button className="linkish" onClick={() => go(x.id)}>{x.name}</button></span>)}
          </nav>
          <div className="row">
            {p.can_upload && !p.archived && <button className="btn sm" onClick={newFolder}>New folder</button>}
            {current && p.my_level >= 2 && <button className="btn sm" onClick={renameFolder}>Rename folder</button>}
            {current && p.my_level >= 2 && <button className="btn sm danger" onClick={deleteFolder}>Delete folder</button>}
          </div>
        </div>
      )}
      {p && !f.q && children.length > 0 && (
        <div className="row">
          {children.map((x) => <button key={x.id} className="btn folder" onClick={() => go(x.id)}><Icon name="projects" />{x.name}<span className="small num">{x.file_count}</span></button>)}
        </div>
      )}
      {p && f.q && all.length > 0 && <div className="small">Searching the whole project, including all folders.</div>}

      <div className="card pad stack">
        <div className="row">
          <input type="search" style={{ flex: "1 1 260px" }} aria-label="Search" placeholder="Search by name or by words inside the files" value={q} onChange={(e) => setQ(e.target.value)} />
          <FilterToggle open={showFilters} active={filtered} onToggle={() => setShowFilters(!showFilters)} />
          <label className={fold + " field"}>Sort by
            <select value={f.sort} onChange={(e) => set({ sort: e.target.value })}>
              <option value="uploaded">Date uploaded</option>
              <option value="modified">Last modified</option>
              <option value="name">Name</option>
              <option value="size">Size</option>
              <option value="type">Type</option>
              {f.q && <option value="relevance">Best match</option>}
            </select>
          </label>
          <label className={fold + " field"}>Order
            <select value={f.order} onChange={(e) => set({ order: e.target.value })} disabled={f.sort === "relevance"}>
              <option value="desc">{f.sort === "name" || f.sort === "type" ? "Z to A" : f.sort === "size" ? "Largest first" : "Newest first"}</option>
              <option value="asc">{f.sort === "name" || f.sort === "type" ? "A to Z" : f.sort === "size" ? "Smallest first" : "Oldest first"}</option>
            </select>
          </label>
        </div>
        <div className={fold + " row"} role="group" aria-label="File type">
          <button className={"chip" + (f.type === "" ? " on" : "")} onClick={() => set({ type: "" })}>All types</button>
          {TYPES.map(([v, label]) => <button key={v} className={"chip" + (f.type === v ? " on" : "")} onClick={() => set({ type: f.type === v ? "" : v })}>{label}</button>)}
        </div>
        <div className={fold + " row"}>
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
            <div className="empty">{filtered ? "No files match these filters." : current ? "No files in this folder yet." : "No files here yet."}</div>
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
                          {file.linked && <> <span className="pill">Google Sheet</span></>}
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
