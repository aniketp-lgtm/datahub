import { Link } from "react-router-dom";
import { api, day, FileRow, size } from "../api";
import { Status, TypeTag, useApp, useLoad } from "../ctx";

export default function Trash() {
  const { toast, confirm, me } = useApp();
  const trash = useLoad<{ items: FileRow[]; folders: { id: string; name: string; project: { id: string; name: string }; location: string; deleted_at: string; deleted_by: string; files: number; folders: number; purge_after: string }[]; trash_days: number; can_purge: boolean }>(() => api("/trash"), []);
  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); toast(ok); trash.reload(); } catch (err: any) { toast(err.message); }
  };
  return (
    <>
      <div>
        <h1>Trash</h1>
        <div className="sub">Deleted files and folders stay here for {trash.data?.trash_days ?? 30} days and can be restored. Only an administrator can delete a file permanently.</div>
      </div>
      {me.system_role === "admin" && <DeletedProjects />}
      <Status error={trash.error} loading={trash.loading && !trash.data} />
      {trash.data && (
        <div className="card scroll">
          {trash.data.items.length === 0 && trash.data.folders.length === 0 ? <div className="empty">The trash is empty.</div> : (
            <table>
              <thead><tr><th>Name</th><th>Project</th><th>Original location</th><th>Deleted</th><th>Deleted by</th><th>Removed for good after</th><th>Size</th><th></th></tr></thead>
              <tbody>
                {trash.data.folders.map((d) => (
                  <tr key={d.id}>
                    <th scope="row"><div className="row" style={{ flexWrap: "nowrap" }}><span className="tag t-pdf">DIR</span><div><strong>{d.name}</strong><div className="small">Folder · {d.files} files, {d.folders} folders inside</div></div></div></th>
                    <td>{d.project.name}</td>
                    <td>{d.location}</td>
                    <td className="num">{day(d.deleted_at)}</td>
                    <td>{d.deleted_by}</td>
                    <td className="num">{day(d.purge_after)}</td>
                    <td className="num">—</td>
                    <td>
                      <div className="row" style={{ flexWrap: "nowrap" }}>
                        <button className="btn sm" onClick={() => act(() => api(`/folders/${d.id}/restore`, { method: "POST" }), `${d.name} restored`)}>Restore</button>
                        {trash.data!.can_purge && <button className="btn sm danger" onClick={async () => (await confirm(`The folder and everything in it (${d.files} files) is deleted for good. This cannot be undone.`, { title: `Permanently delete “${d.name}”?`, action: "Delete for good", danger: true })) && act(() => api(`/folders/${d.id}/purge`, { method: "DELETE" }), "Folder deleted for good")}>Delete for good</button>}
                      </div>
                    </td>
                  </tr>
                ))}
                {trash.data.items.map((f) => (
                  <tr key={f.id}>
                    <th scope="row"><div className="row" style={{ flexWrap: "nowrap" }}><TypeTag type={f.file_type} /><Link className="linkish" to={`/files/${f.id}`}>{f.name}</Link></div></th>
                    <td>{f.project.name}</td>
                    <td>{(f as any).location}</td>
                    <td className="num">{day(f.deleted_at!)}</td>
                    <td>{(f as any).deleted_by}</td>
                    <td className="num">{day(f.purge_after!)}</td>
                    <td className="num">{size(f.size_bytes)}</td>
                    <td>
                      <div className="row" style={{ flexWrap: "nowrap" }}>
                        {f.can_edit && <button className="btn sm" onClick={() => act(() => api(`/files/${f.id}/restore`, { method: "POST" }), `${f.name} restored`)}>Restore</button>}
                        {trash.data!.can_purge && <button className="btn sm danger" onClick={async () => (await confirm("All its versions are deleted too. This cannot be undone.", { title: `Permanently delete “${f.name}”?`, action: "Delete permanently", danger: true })) && act(() => api(`/files/${f.id}/purge`, { method: "DELETE" }), `${f.name} permanently deleted`)}>Delete permanently</button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </>
  );
}

type Gone = { id: string; name: string; group: string; files: number; deleted_at: string; deleted_by: string; purge_after: string };

/** Whole projects in the trash. Shown to administrators only, and only when there are any. */
function DeletedProjects() {
  const { toast } = useApp();
  const list = useLoad<Gone[]>(() => api("/projects/deleted"), []);
  if (!list.data?.length) return null;
  const restore = async (p: Gone) => {
    try { await api(`/projects/${p.id}/restore`, { method: "POST" }); toast(`${p.name} restored`); list.reload(); }
    catch (err: any) { toast(err.message); }
  };
  return (
    <div className="card scroll">
      <table>
        <thead><tr><th>Deleted project</th><th>Group</th><th>Files</th><th>Deleted</th><th>Deleted by</th><th>Removed for good after</th><th></th></tr></thead>
        <tbody>
          {list.data.map((p) => (
            <tr key={p.id}>
              <th scope="row"><strong>{p.name}</strong></th>
              <td>{p.group}</td>
              <td className="num">{p.files}</td>
              <td className="num">{day(p.deleted_at)}</td>
              <td>{p.deleted_by}</td>
              <td className="num">{day(p.purge_after)}</td>
              <td><button className="btn sm" onClick={() => restore(p)}>Restore</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
