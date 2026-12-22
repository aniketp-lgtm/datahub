import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { useApp } from "./ctx";

export type Ask = { projectId: string; fileIds: string[]; folderIds: string[]; whole: boolean; summary: string };

/** Asks for download permission. One request can cover several files, folders or a whole project;
    the approvers then decide file by file. */
export default function RequestDownload({ ask, onClose, onDone }: { ask: Ask; onClose: () => void; onDone: () => void }) {
  const { toast } = useApp();
  const dlg = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState("");
  const [days, setDays] = useState(7);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { dlg.current?.showModal(); }, []);
  const send = async () => {
    setBusy(true); setErr("");
    try {
      const r = await api("/download-requests", { method: "POST", json: { project_id: ask.projectId, file_ids: ask.fileIds, folder_ids: ask.folderIds, whole_project: ask.whole, reason, days } });
      toast(`Request sent for ${r.files} ${r.files === 1 ? "file" : "files"}${r.already_covered ? ` (${r.already_covered} already covered)` : ""}. Track it under Downloads.`);
      onDone(); onClose();
    } catch (e: any) { setErr(e.message); setBusy(false); }
  };
  return (
    <dialog ref={dlg} className="dlg" aria-labelledby="rd-title" onClose={onClose} onClick={(e) => e.target === dlg.current && onClose()}>
      <form onSubmit={(e) => { e.preventDefault(); send(); }}>
        <h2 id="rd-title">Request download</h2>
        <div className="body">{ask.summary}. It goes to your project manager, then your manager, then an administrator. Each of them can approve some files and refuse others.</div>
        <label className="field">Why do you need it?
          <textarea rows={3} autoFocus maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="For example: needed for the client meeting on Friday" /></label>
        <label className="field">Keep the download open for
          <select value={days} onChange={(e) => setDays(+e.target.value)}><option value={1}>1 day</option><option value={7}>7 days</option><option value={30}>30 days</option></select></label>
        {err && <div className="error" role="alert">{err}</div>}
        <div className="actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn pri" disabled={busy || reason.trim().length < 3}>{busy ? "Sending…" : "Send request"}</button>
        </div>
      </form>
    </dialog>
  );
}
