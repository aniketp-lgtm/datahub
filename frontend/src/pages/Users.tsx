import { FormEvent, useState } from "react";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type U = { id: string; email: string; name: string; department: string; system_role: string; is_active: boolean; verified: boolean; group_ids: string[]; project_count: number };
type G = { id: string; name: string; managers: { id: string; name: string }[]; project_count: number };
const blank = { email: "", name: "", department: "", system_role: "user", group_ids: [] as string[] };

export default function Users() {
  const { me, toast, config, confirm } = useApp();
  const [sample, setSample] = useState<{ password: string; files: number; people: { name: string; email: string; role: string }[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const users = useLoad<U[]>(() => api("/admin/users"), []);
  const groups = useLoad<G[]>(() => api("/admin/groups"), []);
  const [form, setForm] = useState(blank);
  const [groupName, setGroupName] = useState("");
  const [link, setLink] = useState<{ email: string; url: string | null; sent: boolean } | null>(null);
  const [error, setError] = useState("");

  const showLink = (email: string, r: any) => setLink({ email, url: r.verify_link, sent: r.email_sent });
  const create = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const r = await api("/admin/users", { method: "POST", json: form });
      showLink(form.email, r);
      setForm(blank); setError(""); users.reload(); groups.reload();
    } catch (err: any) { setError(err.message); }
  };
  const patch = async (u: U, json: any, ok: string) => {
    try { await api(`/admin/users/${u.id}`, { method: "PATCH", json }); toast(ok); } catch (err: any) { toast(err.message); }
    users.reload(); groups.reload();
  };
  const toggleGroup = (u: U, gid: string) => patch(u, { group_ids: u.group_ids.includes(gid) ? u.group_ids.filter((g) => g !== gid) : [...u.group_ids, gid] }, "Groups updated");
  const addGroup = async (e: FormEvent) => {
    e.preventDefault();
    try { await api("/admin/groups", { method: "POST", json: { name: groupName } }); toast("Group created"); setGroupName(""); groups.reload(); } catch (err: any) { toast(err.message); }
  };

  const hasSample = (users.data ?? []).some((u) => u.email === "maya.sample@example.com");
  const loadSample = async (reset = false) => {
    if (reset && !(await confirm("The three sample projects are removed with everything in them, including files you added to them, and loaded again fresh. The six sample people get a new password. Your other projects are not touched.", { title: "Reset the sample data?", action: "Reset sample data", danger: true }))) return;
    setLoading(true);
    try { setSample(await api("/admin/sample-data" + (reset ? "?reset=true" : ""), { method: "POST" })); users.reload(); groups.reload(); }
    catch (err: any) { toast(err.message); }
    setLoading(false);
  };

  const deleteSample = async () => {
    if (!(await confirm("This deletes the three sample projects with all their files, the six sample people, and the log entries about them. Everything else (your own users, projects, files and settings) stays. It cannot be undone.", { title: "Delete all sample data?", action: "Delete sample data", danger: true }))) return;
    setLoading(true);
    try { const r = await api("/admin/sample-data", { method: "DELETE" }); toast(`Sample data deleted: ${r.projects} projects and ${r.people} people.`); setSample(null); users.reload(); groups.reload(); }
    catch (err: any) { toast(err.message); }
    setLoading(false);
  };

  return (
    <>
      <div>
        <h1>Users and groups</h1>
        <div className="sub">Accounts become active only after the person confirms their email through the link and sets a password.</div>
      </div>
      {link && (
        <div className="card pad stack">
          <h2>{link.sent ? `A confirmation email was sent to ${link.email}` : `Confirmation link for ${link.email}`}</h2>
          {link.url ? <><div className="small">Email sending is not set up on this test setup. Pass this link to the person yourself. It works once and expires in 24 hours.</div><code className="link">{link.url}</code></> : !link.sent && <div className="error">The email could not be sent. Check the email settings.</div>}
          <div><button className="btn sm" onClick={() => setLink(null)}>Close</button></div>
        </div>
      )}
      {config.test_mode && users.data && !hasSample && !sample && (
        <div className="card pad row between">
          <div>
            <h2>Sample data</h2>
            <div className="small">Adds six made-up people, three projects with folders and about fifteen files, including some deliberate duplicates. Only available on the test setup.</div>
          </div>
          <button className="btn" disabled={loading} onClick={() => loadSample()}>{loading ? "Loading, this takes a few seconds…" : "Load sample data"}</button>
        </div>
      )}
      {config.test_mode && hasSample && !sample && (
        <div className="card pad row between">
          <div>
            <h2>Sample data</h2>
            <div className="small">Sample files stop downloading after the site restarts, because storage here is temporary. A reset removes the three sample projects and loads them again with fresh files. Delete removes all the sample data and leaves nothing behind. Your other projects are not touched.</div>
          </div>
          <div className="row">
            <button className="btn" disabled={loading} onClick={() => loadSample(true)}>{loading ? "Working, this takes a few seconds…" : "Reset sample data"}</button>
            <button className="btn danger" disabled={loading} onClick={deleteSample}>Delete sample data</button>
          </div>
        </div>
      )}
      {sample && (
        <div className="card pad stack">
          <h2>Sample data is ready</h2>
          <div>All six sample people share this password. It is shown only now, so note it down:</div>
          <code className="link">{sample.password}</code>
          <div className="scroll"><table>
            <thead><tr><th>Person</th><th>Log in with</th><th>Role</th></tr></thead>
            <tbody>{sample.people.map((p) => <tr key={p.email}><th scope="row">{p.name}</th><td>{p.email}</td><td>{p.role}</td></tr>)}</tbody>
          </table></div>
          <div className="small">To try another role, log out and log in as that person (or use a private browser window). If you lose the password, use “Reset password” on a person below.</div>
          <div><button className="btn sm" onClick={() => setSample(null)}>Close</button></div>
        </div>
      )}
      <form className="card pad stack" onSubmit={create}>
        <h2>Add a user</h2>
        {error && <div className="error" role="alert">{error}</div>}
        <div className="row">
          <label className="field">Name<input type="text" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <label className="field">Email<input type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
          <label className="field">Department<input type="text" value={form.department} onChange={(e) => setForm({ ...form, department: e.target.value })} /></label>
          <label className="field">Role
            <select value={form.system_role} onChange={(e) => setForm({ ...form, system_role: e.target.value, group_ids: [] })}>
              <option value="user">Employee</option><option value="manager">Manager</option><option value="admin">Administrator</option>
            </select>
          </label>
        </div>
        {form.system_role === "manager" && (
          <fieldset className="field">Manages these groups
            <div className="checks">
              {(groups.data ?? []).map((g) => <label key={g.id}><input type="checkbox" checked={form.group_ids.includes(g.id)} onChange={() => setForm({ ...form, group_ids: form.group_ids.includes(g.id) ? form.group_ids.filter((x) => x !== g.id) : [...form.group_ids, g.id] })} />{g.name}</label>)}
              {(groups.data ?? []).length === 0 && <span className="small">Create a group first.</span>}
            </div>
          </fieldset>
        )}
        <div className="small">Project managers are not chosen here: a manager or administrator names one per project on the Access page.</div>
        <div><button className="btn pri">Add user and create link</button></div>
      </form>

      <Status error={users.error} loading={users.loading && !users.data} />
      {users.data && (
        <div className="card scroll">
          <table>
            <thead><tr><th>Person</th><th>Role</th><th>Groups managed</th><th>Projects</th><th>Status</th><th></th></tr></thead>
            <tbody>
              {users.data.map((u) => (
                <tr key={u.id}>
                  <th scope="row">{u.name}{u.id === me.id && <span className="small"> (you)</span>}<div className="small">{u.email}{u.department && ` · ${u.department}`}</div></th>
                  <td>
                    <select aria-label={`Role for ${u.name}`} value={u.system_role} disabled={u.id === me.id} onChange={(e) => patch(u, { system_role: e.target.value }, `${u.name}'s role changed`)}>
                      <option value="user">Employee</option><option value="manager">Manager</option><option value="admin">Administrator</option>
                    </select>
                  </td>
                  <td>{u.system_role === "manager" ? <div className="checks">{(groups.data ?? []).map((g) => <label key={g.id}><input type="checkbox" checked={u.group_ids.includes(g.id)} onChange={() => toggleGroup(u, g.id)} />{g.name}</label>)}</div> : <span className="small">{u.system_role === "admin" ? "All" : "None"}</span>}</td>
                  <td className="num">{u.system_role === "admin" ? "All" : u.project_count}</td>
                  <td>{!u.is_active ? <span className="pill grey">Deactivated</span> : u.verified ? <span className="pill good">Active</span> : <span className="pill warn">Email not confirmed</span>}</td>
                  <td><div className="row" style={{ flexWrap: "nowrap" }}>
                    <button className="btn sm" onClick={async () => { try { showLink(u.email, await api(`/admin/users/${u.id}/verify-link`, { method: "POST" })); } catch (err: any) { toast(err.message); } }}>{u.verified ? "Reset password" : "New link"}</button>
                    {u.id !== me.id && <button className="btn sm danger" onClick={() => patch(u, { is_active: !u.is_active }, u.is_active ? `${u.name} deactivated` : `${u.name} reactivated`)}>{u.is_active ? "Deactivate" : "Reactivate"}</button>}
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card">
        <div className="pad stack">
          <h2>Project groups</h2>
          <div className="small">Every project belongs to a group. A manager has authority over all projects in the groups they manage.</div>
          <form className="row" onSubmit={addGroup}>
            <input type="text" required aria-label="Group name" placeholder="New group name" value={groupName} onChange={(e) => setGroupName(e.target.value)} />
            <button className="btn">Add group</button>
          </form>
        </div>
        {(groups.data?.length ?? 0) > 0 && (
          <div className="scroll"><table>
            <thead><tr><th>Group</th><th>Managers</th><th>Projects</th></tr></thead>
            <tbody>{groups.data!.map((g) => <tr key={g.id}><th scope="row">{g.name}</th><td>{g.managers.map((m) => m.name).join(", ") || <span className="small">None yet</span>}</td><td className="num">{g.project_count}</td></tr>)}</tbody>
          </table></div>
        )}
      </div>
    </>
  );
}
