import { FormEvent, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, Project } from "./api";
import { useApp } from "./ctx";

/** The three dots on a project card, and what they open. Each item is shown only to people who may use it. */
export default function ProjectMenu({ p, onChanged }: { p: Project; onChanged: () => void }) {
  const { me, toast } = useApp();
  const go = useNavigate();
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState<"" | "edit" | "delete">("");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", away);
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("mousedown", away); window.removeEventListener("keydown", esc); };
  }, [open]);

  async function pin() {
    try { await api(`/projects/${p.id}/pin`, { method: p.pinned ? "DELETE" : "PUT" }); onChanged(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not change the pin"); }
  }
  async function copy() {
    const link = `${window.location.origin}/projects/${p.id}`;
    try { await navigator.clipboard.writeText(link); toast("Link copied. Only people with access can open it."); }
    catch { toast(`Copy this link: ${link}`); }
  }

  const item = (label: string, act: () => void, danger = false) => (
    <button type="button" role="menuitem" className={danger ? "danger" : ""} onClick={() => { setOpen(false); act(); }}>{label}</button>
  );
  return (
    <div className={"pmore" + (open ? " open" : "")} ref={box}>
      <button type="button" className="pdots" aria-label={`Actions for ${p.name}`} aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(!open)}>⋮</button>
      {open && (
        <div className="pmenu" role="menu">
          {item("Open", () => go(`/projects/${p.id}`))}
          {item("Search the main list", () => go(`/projects/${p.id}/search`))}
          {item("Open master sheet", () => go(`/master-sheets?project=${p.id}`))}
          {p.can_upload && !p.archived && item("Upload files", () => go(`/projects/${p.id}?upload=1`))}
          <hr />
          {item(p.pinned ? "Unpin from top" : "Pin to top", pin)}
          {item("Copy link", copy)}
          {p.my_level >= 2 && item("Manage access", () => go(`/access?project=${p.id}`))}
          {p.my_level >= 3 && item("Rename or edit description", () => setDialog("edit"))}
          {me.system_role === "admin" && <><hr />{item("Delete project", () => setDialog("delete"), true)}</>}
        </div>
      )}
      {dialog === "edit" && <EditDialog p={p} onClose={(changed) => { setDialog(""); if (changed) onChanged(); }} />}
      {dialog === "delete" && <DeleteDialog p={p} onClose={(changed) => { setDialog(""); if (changed) onChanged(); }} />}
    </div>
  );
}

function useModal() {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const el = ref.current!; if (!el.open) el.showModal(); }, []);
  return ref;
}

function EditDialog({ p, onClose }: { p: Project; onClose: (changed: boolean) => void }) {
  const { toast } = useApp();
  const ref = useModal();
  const [name, setName] = useState(p.name);
  const [description, setDescription] = useState(p.description);
  const [error, setError] = useState("");
  async function save(e: FormEvent) {
    e.preventDefault();
    try { await api(`/projects/${p.id}`, { method: "PATCH", json: { name, description } }); toast("Project saved"); onClose(true); }
    catch (err: any) { setError(err.message); }
  }
  return (
    <dialog ref={ref} className="dlg" aria-label="Rename or edit description" onClose={() => onClose(false)}>
      <form onSubmit={save}>
        <h2>Rename or edit description</h2>
        {error && <div className="error" role="alert">{error}</div>}
        <label className="field">Name<input type="text" required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} autoFocus /></label>
        <label className="field">Description<input type="text" value={description} onChange={(e) => setDescription(e.target.value)} /></label>
        <div className="actions">
          <button type="button" className="btn" onClick={() => onClose(false)}>Cancel</button>
          <button className="btn pri" disabled={!name.trim()}>Save</button>
        </div>
      </form>
    </dialog>
  );
}

function DeleteDialog({ p, onClose }: { p: Project; onClose: (changed: boolean) => void }) {
  const { toast } = useApp();
  const ref = useModal();
  const [typed, setTyped] = useState("");
  const [error, setError] = useState("");
  async function remove(e: FormEvent) {
    e.preventDefault();
    try { await api(`/projects/${p.id}`, { method: "DELETE", json: { confirm: typed } }); toast(`“${p.name}” moved to Trash`); onClose(true); }
    catch (err: any) { setError(err.message); }
  }
  return (
    <dialog ref={ref} className="dlg" aria-label="Delete project" onClose={() => onClose(false)}>
      <form onSubmit={remove}>
        <h2>Delete “{p.name}”?</h2>
        <div className="body">The project goes to Trash with its {p.file_count} {p.file_count === 1 ? "file" : "files"}. Nobody can see it until an administrator restores it. After 30 days it is removed for good.</div>
        {error && <div className="error" role="alert">{error}</div>}
        <label className="field">Type the project’s name to confirm<input type="text" value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus /></label>
        <div className="actions">
          <button type="button" className="btn" onClick={() => onClose(false)}>Cancel</button>
          <button className="btn danger solid" disabled={typed.trim() !== p.name}>Delete project</button>
        </div>
      </form>
    </dialog>
  );
}
