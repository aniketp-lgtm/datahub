import { api, day, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Req = { id: string; ref: string; kind: string; subject: string; body: string; status: string; created_at: string; due_at: string; resolved_at: string | null; resolution: string; overdue: boolean;
  user: { id: string; name: string; email: string; erased: boolean } };
type Data = { items: Req[]; policy: { response_days: number; read_notifications_days: number; notifications_days: number; deactivated_days: number } };

export default function PrivacyAdmin({ onChange }: { onChange: () => void }) {
  const { toast, confirm, ask } = useApp();
  const d = useLoad<Data>(() => api("/privacy/admin/requests"), []);
  const answer = async (r: Req, status: "resolved" | "declined") => {
    const note = await ask(status === "resolved" ? "Answer this request" : "Decline this request", "", { label: status === "resolved" ? "What was done (shown to the person)" : "Why it is declined (required)", action: status === "resolved" ? "Mark as resolved" : "Decline" });
    if (note === null) return;
    try { await api(`/privacy/admin/requests/${r.id}/resolve`, { method: "POST", json: { status, note } }); toast(`${r.ref} ${status}.`); d.reload(); onChange(); } catch (e: any) { toast(e.message); }
  };
  const erase = async (r: Req) => {
    if (!(await confirm(`This removes ${r.user.name}'s name, email, phone, picture, access, notifications and contact entries. Files they uploaded stay, under "Deleted user". It cannot be undone.`, { title: "Erase this person's data?", action: "Erase data", danger: true }))) return;
    try { await api(`/privacy/admin/erase/${r.user.id}`, { method: "POST" }); toast("Personal data erased."); d.reload(); onChange(); } catch (e: any) { toast(e.message); }
  };
  const open = d.data?.items.filter((r) => r.status === "open") ?? [];
  const closed = d.data?.items.filter((r) => r.status !== "open") ?? [];
  const row = (r: Req) => (
    <tr key={r.id}>
      <td><strong>{r.ref}</strong><div className="small">{r.kind === "erasure" ? "Deletion" : "Grievance"}</div></td>
      <td><div>{r.user.name}</div><div className="small">{r.user.email}</div></td>
      <td><div style={{ fontWeight: 500 }}>{r.subject}</div>{r.body && <div className="small">{r.body}</div>}{r.resolution && <div className="small">Answer: {r.resolution}</div>}</td>
      <td className="num">{day(r.created_at)}<div className="small">{r.status === "open" ? <>Due {day(r.due_at)} {r.overdue && <span className="pill bad">Overdue</span>}</> : <span className={"pill " + (r.status === "resolved" ? "good" : "grey")}>{r.status === "resolved" ? "Resolved" : "Declined"}</span>}</div></td>
      <td>{r.status === "open" && (
        <div className="row">
          {r.kind === "erasure" && !r.user.erased && <button className="btn danger sm" onClick={() => erase(r)}>Erase data</button>}
          <button className="btn sm" onClick={() => answer(r, "resolved")}>Resolve</button>
          <button className="btn sm" onClick={() => answer(r, "declined")}>Decline</button>
        </div>)}</td>
    </tr>
  );
  const table = (rows: Req[], empty: string) => rows.length === 0 ? <div className="empty">{empty}</div> : (
    <table><thead><tr><th>Reference</th><th>From</th><th>Request</th><th>Received</th><th></th></tr></thead><tbody>{rows.map(row)}</tbody></table>);
  return (
    <>
      <div><h1>Privacy requests</h1><div className="sub">Deletion requests and complaints from people about their own data. Each must be answered within {d.data?.policy.response_days ?? 30} days.</div></div>
      <Status error={d.error} loading={d.loading && !d.data} />
      {d.data && (
        <>
          <div className="card scroll"><div className="pad"><h2>Open ({open.length})</h2></div>{table(open, "Nothing is waiting.")}</div>
          <div className="card scroll"><div className="pad"><h2>Answered</h2></div>{table(closed, "No answered requests yet.")}</div>
          <div className="card"><div className="pad stack" style={{ gap: 6 }}>
            <h2>What is cleaned up automatically, every day</h2>
            <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
              <li>Notifications that were read: removed after {d.data.policy.read_notifications_days} days. Any notification: after {d.data.policy.notifications_days} days.</li>
              <li>Accounts deactivated for {d.data.policy.deactivated_days} days: personal details erased. Their uploads stay under "Deleted user".</li>
              <li>Deleting a file's contacts, trash and old versions follow the existing rules. The audit log is kept.</li>
            </ul>
            <div className="small">Last checked: {when(new Date().toISOString())}</div>
          </div></div>
        </>
      )}
    </>
  );
}
