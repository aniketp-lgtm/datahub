import { useState } from "react";
import { api } from "../api";
import { Status, useApp, useLoad } from "../ctx";

export type NoticeData = { version: string; sections: { title: string; text: string }[]; grievance_email: string; admins: { name: string; email: string }[];
  response_days: number; accepted_version: string | null; accepted_at: string | null; history: { action: string; version: string; at: string }[] };

export function NoticeBody({ n }: { n: NoticeData }) {
  return (
    <div className="stack" style={{ gap: 16 }}>
      {n.sections.map((s) => <div key={s.title}><h3>{s.title}</h3><p style={{ margin: "4px 0 0", color: "var(--muted)", maxWidth: "70ch" }}>{s.text}</p></div>)}
      <div>
        <h3>Questions or complaints</h3>
        <p style={{ margin: "4px 0 0", color: "var(--muted)", maxWidth: "70ch" }}>
          {n.grievance_email ? <>Write to <a href={`mailto:${n.grievance_email}`}>{n.grievance_email}</a>, or use</> : "Use"} the form under Settings, Privacy and data. We answer within {n.response_days} days. Administrators: {n.admins.map((a) => a.name).join(", ") || "none listed"}.
        </p>
      </div>
      <div className="small">Notice version {n.version}</div>
    </div>
  );
}

/** Shown once after sign-in until the person has read and accepted it. */
export default function Notice({ onDone, onLogout }: { gate?: boolean; onDone: () => void; onLogout: () => void }) {
  const { toast } = useApp();
  const d = useLoad<NoticeData>(() => api("/privacy/notice"), []);
  const [busy, setBusy] = useState(false);
  const accept = async () => {
    setBusy(true);
    try { await api("/privacy/notice/accept", { method: "POST" }); onDone(); } catch (e: any) { toast(e.message); setBusy(false); }
  };
  return (
    <div className="center-page">
      <div className="card notice-card">
        <div className="pad stack" style={{ gap: 16 }}>
          <div><h1>How DataHub uses your information</h1><div className="sub">Please read this before you continue.</div></div>
          <Status error={d.error} loading={d.loading && !d.data} />
          {d.data && <NoticeBody n={d.data} />}
        </div>
        <div className="sfoot">
          <button className="btn" onClick={onLogout}>Log out</button>
          <button className="btn pri" disabled={!d.data || busy} onClick={accept}>{busy ? "Saving…" : "I have read this and agree"}</button>
        </div>
      </div>
    </div>
  );
}

