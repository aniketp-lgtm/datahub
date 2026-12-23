import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, day, FileRow, Folder, Project, query, size } from "../api";
import { Status, TypeTag, useApp, useLoad } from "../ctx";
import Explorer from "../Explorer";
import { FilterToggle, Icon } from "../ui";
import MasterSheets from "./MasterSheets";

const TYPES = [["spreadsheet", "Spreadsheets"], ["presentation", "Presentations"], ["pdf", "PDF"], ["word", "Word"], ["audio", "Audio"]];
const SIZES: Record<string, [number | "", number | ""]> = { "": ["", ""], small: ["", 1048576], medium: [1048576, 52428800], large: [52428800, ""] };
const blank = { q: "", type: "", uploader_id: "", tag: "", date_from: "", date_to: "", size: "", sort: "uploaded", order: "desc" };

/** Shows [[matched words]] from the server as highlights. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/\[\[|\]\]/);
  return <div className="snippet">…{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}…</div>;
}

type Past = { id: string; query: string; uses: number };

/** The search box, with the person's own recent searches below it. A search is remembered when they press
    Enter or leave the box. Only they can see the list, and they can remove entries or clear it. */
function SearchBox({ value, onChange, projectId }: { value: string; onChange: (v: string) => void; projectId: string | null }) {
  const [open, setOpen] = useState(false);
  const [past, setPast] = useState<Past[]>([]);
  const [at, setAt] = useState(-1);
  const saved = useRef("");
  const wrap = useRef<HTMLDivElement>(null);
  const load = () => api<Past[]>("/search-history" + query({ project_id: projectId })).then(setPast).catch(() => {});
  const remember = (text: string) => {
    const t = text.trim();
    if (t.length < 2 || t === saved.current) return;
    saved.current = t;
    api("/search-history", { method: "POST", json: { query: t, project_id: projectId } }).catch(() => {});
  };
  useEffect(() => { saved.current = ""; setPast([]); }, [projectId]);
  useEffect(() => {
    const away = (e: MouseEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, []);
  const shown = past.filter((p) => p.query.toLowerCase().includes(value.trim().toLowerCase()) && p.query !== value).slice(0, 8);
  const use = (p: Past) => { onChange(p.query); remember(p.query); setOpen(false); };
  const drop = async (p: Past) => { await api(`/search-history/${p.id}`, { method: "DELETE" }).catch(() => {}); setPast((l) => l.filter((x) => x.id !== p.id)); };
  const clear = async () => { await api("/search-history", { method: "DELETE" }).catch(() => {}); setPast([]); };
  return (
    <div className="sbox" ref={wrap} style={{ flex: "1 1 260px" }}>
      <input type="search" aria-label="Search" aria-expanded={open && shown.length > 0} aria-autocomplete="list" placeholder="Search by name or by words inside the files" value={value}
        onFocus={() => { setOpen(true); load(); }} onClick={() => setOpen(true)} onChange={(e) => { onChange(e.target.value); setAt(-1); setOpen(true); }}
        onBlur={() => remember(value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") { if (open && at >= 0 && shown[at]) use(shown[at]); else { remember(value); setOpen(false); } }
          else if (e.key === "ArrowDown" && shown.length) { e.preventDefault(); setOpen(true); setAt((a) => Math.min(shown.length - 1, a + 1)); }
          else if (e.key === "ArrowUp" && shown.length) { e.preventDefault(); setAt((a) => Math.max(-1, a - 1)); }
          else if (e.key === "Escape") setOpen(false);
        }} />
      {open && shown.length > 0 && (
        <ul className="shist" role="listbox" aria-label="Recent searches">
          <li className="small head"><span>Recent searches</span><button type="button" className="linkish" onClick={clear}>Clear all</button></li>
          {shown.map((p, i) => (
            <li key={p.id} role="option" aria-selected={i === at} className={i === at ? "on" : ""}>
              <button type="button" className="use" onMouseDown={(e) => e.preventDefault()} onClick={() => use(p)}><Icon name="search" size={14} />{p.query}</button>
              <button type="button" className="x" aria-label={`Remove “${p.query}” from your history`} onMouseDown={(e) => e.preventDefault()} onClick={() => drop(p)}>✕</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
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
  const [view, setView] = useState<"files" | "master">("files"); // All files only: the files, or the master sheet of a project
  const input = useRef<HTMLInputElement>(null);
  const newFolderRef = useRef<(() => void) | null>(null);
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
  const allIds = async () => (await api<{ ids: string[] }>("/files" + query({ project_id: projectId, folder: folderParam, q: f.q, type: f.type, uploader_id: f.uploader_id, tag: f.tag, date_from: f.date_from, date_to: f.date_to, min_size, max_size, ids_only: "true" }))).ids;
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

  if (!projectId && view === "master") {
    return (
      <>
        <div className="row between"><div><h1>All files</h1></div>
          <div className="seg"><button onClick={() => setView("files")}>Files</button><button className="on">Master sheets</button></div></div>
        <MasterSheets />
      </>
    );
  }

  return (
    <>
      <div className="row between">
        <div>
          <h1>{projectId ? p?.name ?? "…" : "All files"}</h1>
          {!projectId && <div className="seg" style={{ margin: "6px 0" }}><button className="on">Files</button><button onClick={() => setView("master")}>Master sheets</button></div>}
          <div className="sub">{projectId ? (p ? `${p.group.name} · your access: ${p.my_role}` : "") : "Every file in the projects you can see."}</div>
        </div>
        {p && <div className="row"><Link className="btn" to={`/projects/${p.id}/search`}>Search the main list</Link><Link className="btn" to={`/projects/${p.id}/model`}>Client model</Link>{p.my_level >= 2 && <Link className="btn" to={`/access?project=${p.id}`}>Manage access</Link>}</div>}
      </div>

      {p && !p.model_version && (
        <div className="model-card none">
          <div className="grow"><strong>This project has no client model yet</strong>
            <div className="small">{p.my_level >= 2 ? "Upload the client model first: it checks every spreadsheet you add and matches its columns." : "A project manager needs to upload the client model. Until then spreadsheets are not checked."}</div></div>
          <Link className="btn pri" to={`/projects/${p.id}/model`}>{p.my_level >= 2 ? "Upload the client model" : "About the client model"}</Link>
        </div>
      )}
      {p && p.model_version && (
        <div className="model-card">
          <div className="grow"><strong>Client model v{p.model_version}</strong>
            <div className="small">{p.files_to_review > 0 ? `${p.files_to_review} ${p.files_to_review === 1 ? "spreadsheet has" : "spreadsheets have"} columns to match.` : "All spreadsheets are matched to the model."}</div></div>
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
      <div className="card pad stack">
        <div className="row">
          <SearchBox value={q} onChange={setQ} projectId={projectId ?? null} />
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
      {(!projectId || p) && (
        <Explorer project={p ?? null} folders={all} files={list.data?.items ?? []} total={total} folderId={folderId} searching={!!f.q}
          sort={f.sort} order={f.order} onSort={(sort, order) => set({ sort, order })} go={go} reload={refresh} loading={list.loading && !list.data}
          allIds={allIds} download={download} newFolderRef={newFolderRef} />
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
