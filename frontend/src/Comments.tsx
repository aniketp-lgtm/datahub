// Comments on the person or company whose record is open. They stay with them when the master sheet is rebuilt.
import { useEffect, useState } from "react";
import { api, day } from "./api";
import { useApp } from "./ctx";

type Comment = { id: string; text: string; who: string; at: string; project: string; resolved: boolean; can_resolve: boolean };
type Found = { comments: Comment[]; projects: { id: string; name: string }[] };
type Props = { projects: string; view: string; row: number; built: string; version: string; onChange: () => void };

export default function Comments({ projects, view, row, built, version, onChange }: Props) {
  const { toast } = useApp();
  const [data, setData] = useState<Found | null>(null);
  const [text, setText] = useState("");
  const [project, setProject] = useState("");
  const [showResolved, setShowResolved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const at = `projects=${projects}&view=${view}`;
  useEffect(() => { setText(""); setData(null); setProject(""); }, [row, at]);
  useEffect(() => {
    let live = true;
    api<Found>(`/record-comments?${at}&row=${row}&built=${encodeURIComponent(built)}`).then((r) => live && setData(r)).catch(() => {});
    return () => { live = false; };
  }, [at, row, built, version, tick]);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); setTick((t) => t + 1); onChange(); } catch (e: any) { toast(e.message); } finally { setBusy(false); }
  };
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    run(async () => { await api(`/record-comments?${at}`, { method: "POST", json: { row, built, text, project_id: project || null } }); setText(""); });
  };
  if (!data) return null;
  const open = data.comments.filter((c) => !c.resolved);
  const resolved = data.comments.length - open.length;
  return (
    <section className="stack" style={{ gap: 8 }} aria-label="Comments">
      <strong>{open.length} open {open.length === 1 ? "comment" : "comments"}</strong>
      {(showResolved ? data.comments : open).map((c) => (
        <div key={c.id} className="card pad" style={{ padding: "8px 12px", opacity: c.resolved ? 0.65 : 1 }}>
          <div className="small">{c.who} · {day(c.at)}{projects.includes(",") && ` · ${c.project}`}{c.resolved && " · resolved"}</div>
          <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{c.text}</div>
          {!c.resolved && c.can_resolve && <button type="button" className="linkish small" disabled={busy} onClick={() => run(() => api(`/record-comments/${c.id}/resolve?projects=${projects}`, { method: "POST" }))}>Resolve</button>}
        </div>
      ))}
      {resolved > 0 && <button type="button" className="linkish small" onClick={() => setShowResolved(!showResolved)}>{showResolved ? "Hide" : `Show ${resolved}`} resolved</button>}
      <form className="stack" style={{ gap: 6 }} onSubmit={add}>
        <textarea aria-label="Add a comment" placeholder="Add a comment…" rows={2} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          {data.projects.length > 1 && <select aria-label="Project the comment belongs to" value={project || data.projects[0].id} onChange={(e) => setProject(e.target.value)}>
            {data.projects.map((p) => <option key={p.id} value={p.id}>Seen in {p.name}</option>)}
          </select>}
          <button type="submit" className="btn sm" disabled={busy || !text.trim()}>Comment</button>
        </div>
      </form>
    </section>
  );
}
