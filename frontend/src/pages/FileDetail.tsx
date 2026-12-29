import { useEffect, useRef, useState, lazy, Suspense } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, day, FileRow, Finding, Folder, size, TYPE_LABEL, when } from "../api";
import FindingCard from "../Finding";
import Preview from "../Preview";
import RequestDownload from "../RequestDownload";
import SheetEditor from "../SheetEditor";
// the full grid is large, so it is fetched only when a linked sheet is opened
const SheetGrid = lazy(() => import("../SheetGrid"));
const PHONE = window.matchMedia("(max-width:700px)");   // phones keep the simple editor
import { Status, TypeTag, useApp, useLoad } from "../ctx";

type Detail = FileRow & { versions: { version_no: number; size_bytes: number; uploaded_at: string; uploader: string }[]; text_preview: string | null; duplicates: Finding[] };

export default function FileDetail() {
  const { fileId } = useParams();
  const { toast, confirm, me } = useApp();
  const [asking, setAsking] = useState(false);
  const navigate = useNavigate();
  const file = useLoad<Detail>(() => api(`/files/${fileId}`), [fileId]);
  useEffect(() => {
    window.addEventListener("dh-files-changed", file.reload);
    return () => window.removeEventListener("dh-files-changed", file.reload);
  }, [file.reload]);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [tags, setTags] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const d = file.data;
  const projectOf = d?.project.id;
  const folders = useLoad<Folder[]>(() => (projectOf ? api(`/projects/${projectOf}/folders`) : Promise.resolve([])), [projectOf]);
  const path = (id: string | null): string => {
    const x = (folders.data ?? []).find((y) => y.id === id);
    return x ? (x.parent_id ? path(x.parent_id) + " / " : "") + x.name : "";
  };

  useEffect(() => {
    if (d?.status !== "processing" || file.loading) return; // ask again only after the last answer arrived
    const t = window.setTimeout(file.reload, 3000);
    return () => window.clearTimeout(t);
  }, [d?.status, file.loading, file.reload]);

  if (!d) return file.error ? <div className="card empty">This file was not found, or you do not have access to it. <Link to="/files">Back to files</Link></div> : <Status error="" loading />;

  const act = async (fn: () => Promise<any>, ok: string, after?: () => void) => {
    try { await fn(); toast(ok); after ? after() : file.reload(); } catch (err: any) { toast(err.message); }
  };
  const download = (version?: number) => act(async () => {
    const { url } = await api(`/files/${d.id}/download` + (version ? `?version=${version}` : ""));
    window.location.assign(url);
  }, "Download started. The link expires in a few minutes.", () => {});
  const save = () => act(() => api(`/files/${d.id}`, { method: "PATCH", json: { name, tags: tags.split(",") } }), "Saved", () => { setEditing(false); file.reload(); });
  const newVersion = (f: File) => {
    const form = new FormData();
    form.append("file", f);
    act(() => api(`/files/${d.id}/versions`, { method: "POST", form }), "New version uploaded");
    if (input.current) input.current.value = "";
  };
  const trashed = !!d.deleted_at;

  return (
    <>
      <nav className="crumb" aria-label="Breadcrumb"><Link to="/">Projects</Link> / <Link to={`/projects/${d.project.id}`}>{d.project.name}</Link> / File</nav>
      <div className="row between">
        <div className="row" style={{ minWidth: 0 }}>
          <TypeTag type={d.file_type} />
          <h1 style={{ overflowWrap: "anywhere" }}>{d.name}</h1>
          {d.status === "processing" && <span className="pill warn">Processing</span>}
          {d.status === "rejected" && <span className="pill bad">Rejected</span>}
          {d.linked && <span className="pill">Google Sheet</span>}
          {trashed && <span className="pill bad">In trash</span>}
        </div>
        <div className="row">
          {!trashed && (d.download === "free" || d.download === "granted") && <button className="btn pri" disabled={d.status !== "ready"} onClick={() => download()}>{d.linked ? "Download a copy" : "Download"}</button>}
          {!trashed && d.download === "none" && me.system_role !== "admin" && <button className="btn pri" disabled={d.status !== "ready"} onClick={() => setAsking(true)}>Request download</button>}
          {!trashed && d.download === "pending" && <button className="btn" disabled title="Waiting for approval. See the Downloads page.">Download requested</button>}
          {!trashed && d.can_edit && <button className="btn" onClick={() => { setName(d.name); setTags(d.tags.join(", ")); setEditing(!editing); }}>Rename or tag</button>}
          {!trashed && d.can_edit && !d.linked && <><input ref={input} type="file" hidden onChange={(e) => e.target.files?.[0] && newVersion(e.target.files[0])} /><button className="btn" onClick={() => input.current?.click()}>Upload new version</button></>}
          {!trashed && d.can_edit && <button className="btn danger" onClick={async () => (await confirm("It can be restored from the trash for 30 days.", { title: `Move “${d.name}” to the trash?`, action: "Move to trash", danger: true })) && act(() => api(`/files/${d.id}`, { method: "DELETE" }), "Moved to trash", () => navigate(`/projects/${d.project.id}`))}>Move to trash</button>}
          {trashed && d.can_edit && <button className="btn pri" onClick={() => act(() => api(`/files/${d.id}/restore`, { method: "POST" }), "Restored")}>Restore</button>}
        </div>
      </div>
      {d.status === "rejected" && <div className="error">{d.status_note}</div>}
      {editing && (
        <div className="card pad row">
          <label className="field" style={{ flex: "1 1 260px" }}>Name<input type="text" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <label className="field" style={{ flex: "1 1 260px" }}>Tags, comma separated<input type="text" value={tags} onChange={(e) => setTags(e.target.value)} /></label>
          <button className="btn pri" style={{ alignSelf: "flex-end" }} onClick={save}>Save</button>
        </div>
      )}
      {d.duplicates.length > 0 && !trashed && (
        <div className="card">
          <div className="pad" style={{ borderBottom: "1px solid var(--line)" }}><h2>Possible duplicates</h2><div className="small">Nothing is removed automatically. The uploader or a project manager decides.</div></div>
          {d.duplicates.map((x) => <FindingCard key={x.id} d={x} onDone={file.reload} />)}
        </div>
      )}
      <div className="split">
        <div className="wide stack">
          {d.status === "ready" && !trashed
            ? (d.linked ? (PHONE.matches ? <SheetEditor fileId={d.id} /> : <Suspense fallback={<div className="card skel" role="status" aria-label="Loading"><i /><i /><i /></div>}><SheetGrid key={d.id} fileId={d.id} /></Suspense>) : <Preview key={`${d.id}-${d.current_version}`} fileId={d.id} name={d.name} />)
            : <div className="card empty">{d.status === "processing" ? "Still processing…" : trashed ? "Restore the file to preview it." : "No preview."}</div>}
          {d.file_type === "audio" && <div className="small">Audio transcription is not switched on yet, so this file is found by name and tags only.</div>}
          {d.extraction_failed && d.file_type !== "audio" && <div className="small">The text of this file could not be read, so it is found by name and tags only.</div>}
          <div className="card scroll">
            <div className="pad"><h2>Versions</h2></div>
            <table>
              <thead><tr><th>Version</th><th>Uploaded by</th><th>When</th><th>Size</th><th></th></tr></thead>
              <tbody>
                {d.versions.map((v) => (
                  <tr key={v.version_no}>
                    <th scope="row">v{v.version_no}{v.version_no === d.current_version && <> <span className="pill good">Current</span></>}</th>
                    <td>{v.uploader}</td><td className="num">{when(v.uploaded_at)}</td><td className="num">{size(v.size_bytes)}</td>
                    <td>{!trashed && d.status === "ready" && (d.download === "free" || d.download === "granted") && <button className="btn sm" onClick={() => download(v.version_no)}>Download</button>}
                      {!trashed && d.status === "ready" && d.can_edit && !d.linked && v.version_no !== d.current_version && <button className="btn sm" style={{ marginLeft: 6 }} onClick={async () => (await confirm("Its content becomes the current file, as a new version. Nothing is deleted.", { title: `Restore version ${v.version_no}?`, action: "Restore" })) && act(() => api(`/files/${d.id}/versions/${v.version_no}/restore`, { method: "POST" }), `Version ${v.version_no} restored`)}>Restore</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <aside>
          <div className="card pad">
            <dl>
              <dt>Project</dt><dd><Link to={`/projects/${d.project.id}`}>{d.project.name}</Link></dd>
              <dt>Folder</dt><dd>{d.can_edit && !trashed && (folders.data ?? []).length > 0 ? (
                <select aria-label="Folder" style={{ height: 34, width: "100%" }} value={d.folder_id ?? ""} onChange={(e) => act(() => api(`/files/${d.id}`, { method: "PATCH", json: { folder_id: e.target.value || null } }), "File moved")}>
                  <option value="">Top level</option>
                  {(folders.data ?? []).map((x) => ({ id: x.id, label: path(x.id) })).sort((a, b) => a.label.localeCompare(b.label)).map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
                </select>
              ) : path(d.folder_id) || "Top level"}</dd>
              <dt>Type</dt><dd>{TYPE_LABEL[d.file_type]?.[0]}</dd>
              <dt>Size</dt><dd className="num">{size(d.size_bytes)}</dd>
              <dt>Uploaded by</dt><dd>{d.uploader.name}</dd>
              <dt>Uploaded</dt><dd>{day(d.uploaded_at)}</dd>
              <dt>Modified</dt><dd>{when(d.updated_at)}</dd>
              <dt>Tags</dt><dd>{d.tags.length ? d.tags.join(", ") : "None"}</dd>
            </dl>
          </div>
        </aside>
      </div>
    {asking && <RequestDownload ask={{ projectId: d.project.id, fileIds: [d.id], folderIds: [], whole: false, summary: `“${d.name}”` }} onClose={() => setAsking(false)} onDone={() => { file.reload(); window.dispatchEvent(new Event("dh-downloads")); }} />}
    </>
  );
}
