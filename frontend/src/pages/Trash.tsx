import { Link } from "react-router-dom";
import { api, day, FileRow, size } from "../api";
import { Status, TypeTag, useApp, useLoad } from "../ctx";

export default function Trash() {
  const { toast, confirm } = useApp();
  const trash = useLoad<{ items: FileRow[]; trash_days: number; can_purge: boolean }>(() => api("/trash"), []);
  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); toast(ok); trash.reload(); } catch (err: any) { toast(err.message); }
  };
  return (
    <>
      <div>
        <h1>Trash</h1>
        <div className="sub">Deleted files stay here for {trash.data?.trash_days ?? 30} days and can be restored. Only an administrator can delete a file permanently.</div>
      </div>
      <Status error={trash.error} loading={trash.loading && !trash.data} />
      {trash.data && (
        <div className="card scroll">
          {trash.data.items.length === 0 ? <div className="empty">The trash is empty.</div> : (
            <table>
              <thead><tr><th>Name</th><th>Project</th><th>Deleted</th><th>Removed for good after</th><th>Size</th><th></th></tr></thead>
              <tbody>
                {trash.data.items.map((f) => (
                  <tr key={f.id}>
                    <th scope="row"><div className="row" style={{ flexWrap: "nowrap" }}><TypeTag type={f.file_type} /><Link className="linkish" to={`/files/${f.id}`}>{f.name}</Link></div></th>
                    <td>{f.project.name}</td>
                    <td className="num">{day(f.deleted_at!)}</td>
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
