import { useState } from "react";
import { Link } from "react-router-dom";
import { api, day, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Trail = { stage: string; name: string; decision: string; note: string; at: string };
type Item = { id: string; file: { id: string; name: string; size_bytes: number }; stage: string; state: string; expires_at: string | null; revoked: boolean; trail: Trail[] };
type Req = { id: string; user: { name: string; department: string }; project: { id: string; name: string }; reason: string; days: number; whole_project: boolean; created_at: string; stage?: string; items: Item[] };
type Data = { to_decide: Req[]; mine: Req[]; grants: { id: string; user: string; project: string; file: string; expires_at: string }[] };
const STAGE: Record<string, string> = { project_manager: "project manager", manager: "manager", admin: "administrator" };

function status(i: Item): [string, string] {
  if (i.state === "granted") return i.revoked ? ["Withdrawn", "bad"] : new Date(i.expires_at!) < new Date() ? ["Expired", "grey"] : [`Approved until ${day(i.expires_at!)}`, "good"];
  if (i.state === "denied") return ["Refused", "bad"];
  if (i.state === "cancelled") return ["Cancelled", "grey"];
  return [`Waiting for the ${STAGE[i.stage]}`, "warn"];
}

function Decide({ r, admin, onDone }: { r: Req; admin: boolean; onDone: () => void }) {
  const { toast } = useApp();
  const [on, setOn] = useState<Set<string>>(new Set(r.items.map((i) => i.id)));
  const [note, setNote] = useState("");
  const [days, setDays] = useState(r.days);
  const [busy, setBusy] = useState(false);
  const toggle = (id: string) => setOn((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const send = async (approve: boolean) => {
    setBusy(true);
    const chosen = r.items.filter((i) => on.has(i.id)).map((i) => i.id);
    const rest = r.items.filter((i) => !on.has(i.id)).map((i) => i.id);
    // "Approve selected" approves the ticked files and refuses the rest; "Refuse selected" does the opposite.
    const body = approve ? { approve: chosen, deny: rest } : { approve: rest, deny: chosen };
    try {
      const out = await api(`/download-requests/${r.id}/decide`, { method: "POST", json: { ...body, note, days: admin ? days : null } });
      toast(out.failed ? `${out.done} decided, ${out.failed} could not be: ${out.results.find((x: any) => !x.ok)?.error}` : `${out.done} ${out.done === 1 ? "file" : "files"} decided`);
      onDone();
    } catch (e: any) { toast(e.message); }
    setBusy(false);
  };
  return (
    <div className="card pad stack">
      <div className="row between">
        <div><strong>{r.user.name}</strong> {r.user.department && <span className="small">({r.user.department})</span>} asks to download from <Link to={`/projects/${r.project.id}`}>{r.project.name}</Link>{r.whole_project && <> <span className="pill">Whole project</span></>}</div>
        <div className="small num">{when(r.created_at)} · asked for {r.days} {r.days === 1 ? "day" : "days"}</div>
      </div>
      <div className="small">“{r.reason}”</div>
      <div className="scroll" style={{ maxHeight: 260 }}>
        {r.items.map((i) => (
          <label key={i.id} className="row" style={{ gap: 10, padding: "4px 0", flexWrap: "nowrap" }}>
            <input type="checkbox" checked={on.has(i.id)} onChange={() => toggle(i.id)} />
            <span style={{ minWidth: 0, overflowWrap: "anywhere" }}>{i.file.name}</span>
            {i.trail.length > 0 && <span className="small">approved by {i.trail.filter((t) => t.decision === "approved").map((t) => t.name).join(", ")}</span>}
          </label>
        ))}
      </div>
      <div className="row">
        <button className="btn sm" onClick={() => setOn(new Set(r.items.map((i) => i.id)))}>Tick all</button>
        <button className="btn sm" onClick={() => setOn(new Set())}>Untick all</button>
        <span className="small">{on.size} of {r.items.length} ticked</span>
      </div>
      <div className="row">
        <input type="text" style={{ flex: "1 1 220px" }} aria-label="Note" placeholder="Note to the requester (optional)" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
        {admin && <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>Open for
          <select value={days} onChange={(e) => setDays(+e.target.value)}>{[1, 7, 30].filter((d) => d <= r.days).map((d) => <option key={d} value={d}>{d} {d === 1 ? "day" : "days"}</option>)}</select></label>}
      </div>
      <div className="row">
        <button className="btn pri" disabled={busy || on.size === 0} onClick={() => send(true)} title="Approves the ticked files and refuses the others">{admin ? "Grant ticked files" : "Approve ticked files"}{on.size < r.items.length ? `, refuse ${r.items.length - on.size}` : ""}</button>
        <button className="btn danger" disabled={busy || on.size === 0} onClick={() => send(false)} title="Refuses the ticked files and approves the others">Refuse ticked files{on.size < r.items.length ? `, ${admin ? "grant" : "approve"} ${r.items.length - on.size}` : ""}</button>
      </div>
    </div>
  );
}

export default function Downloads() {
  const { me, toast, confirm } = useApp();
  const d = useLoad<Data>(() => api("/download-requests"), []);
  const admin = me.system_role === "admin";
  const act = async (fn: () => Promise<any>, ok: string) => { try { await fn(); toast(ok); } catch (e: any) { toast(e.message); } d.reload(); window.dispatchEvent(new Event("dh-downloads")); };
  return (
    <>
      <div>
        <h1>Downloads</h1>
        <div className="sub">{admin ? "Administrators can download any file. Requests reach you after the project manager and manager have approved them." : "Downloading needs approval. A request goes to your project manager, then your manager, then an administrator."}</div>
      </div>
      <Status error={d.error} loading={d.loading && !d.data} />
      {d.data && (
        <>
          {d.data.to_decide.length > 0 && <h2 style={{ margin: "8px 0 0" }}>Waiting for you</h2>}
          {d.data.to_decide.map((r) => <Decide key={r.id + r.items.length} r={r} admin={admin} onDone={() => { d.reload(); window.dispatchEvent(new Event("dh-downloads")); }} />)}
          <h2 style={{ margin: "8px 0 0" }}>{admin ? "Your requests" : "My requests"}</h2>
          {admin && <div className="small">Administrators do not need to request downloads; this list is empty unless you asked before.</div>}
          {d.data.mine.length === 0 ? <div className="card empty">You have not asked for any downloads. Select files in a project and choose “Request download”.</div> : d.data.mine.map((r) => (
            <div className="card pad stack" key={r.id}>
              <div className="row between">
                <div><Link to={`/projects/${r.project.id}`}>{r.project.name}</Link> · {r.items.length} {r.items.length === 1 ? "file" : "files"}{r.whole_project && <> <span className="pill">Whole project</span></>} <span className="small">“{r.reason}”</span></div>
                <div className="row"><span className="small num">{when(r.created_at)}</span>
                  {r.items.some((i) => i.state === "pending") && <button className="btn sm" onClick={() => act(() => api(`/download-requests/${r.id}/cancel`, { method: "POST" }), "Request cancelled")}>Cancel the rest</button>}</div>
              </div>
              <details>
                <summary className="small">{(() => { const c: Record<string, number> = {}; r.items.forEach((i) => { const k = status(i)[0].split(" until")[0].split(" for")[0]; c[k] = (c[k] ?? 0) + 1; }); return Object.entries(c).map(([k, n]) => `${n} ${k.toLowerCase()}`).join(" · "); })()}</summary>
                <table><thead><tr><th>File</th><th>Status</th><th>Decisions</th></tr></thead><tbody>
                  {r.items.map((i) => { const [label, tone] = status(i); return (
                    <tr key={i.id}><td style={{ overflowWrap: "anywhere" }}>{i.state === "granted" && !i.revoked ? <Link to={`/files/${i.file.id}`}>{i.file.name}</Link> : i.file.name}</td>
                      <td><span className={"pill " + tone}>{label}</span></td>
                      <td className="small">{i.trail.map((t) => `${t.name} (${STAGE[t.stage]}) ${t.decision}${t.note ? `: ${t.note}` : ""}`).join(" → ")}</td></tr>); })}
                </tbody></table>
              </details>
            </div>
          ))}
          {admin && (
            <div className="card scroll">
              <div className="pad"><h2>Open permissions</h2><div className="small">Granted downloads that are still valid. You can withdraw one at any time.</div></div>
              {d.data.grants.length === 0 ? <div className="empty">None at the moment.</div> : (
                <table><thead><tr><th>Person</th><th>File</th><th>Project</th><th>Open until</th><th></th></tr></thead><tbody>
                  {d.data.grants.map((g) => <tr key={g.id}><td>{g.user}</td><td style={{ overflowWrap: "anywhere" }}>{g.file}</td><td>{g.project}</td><td className="num">{day(g.expires_at)}</td>
                    <td><button className="btn sm danger" onClick={async () => (await confirm(`${g.user} will no longer be able to download “${g.file}”.`, { title: "Withdraw this permission?", action: "Withdraw", danger: true })) && act(() => api(`/download-grants/${g.id}/revoke`, { method: "POST" }), "Permission withdrawn")}>Withdraw</button></td></tr>)}
                </tbody></table>
              )}
            </div>
          )}
        </>
      )}
    </>
  );
}
