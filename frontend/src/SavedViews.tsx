import { useApp, useLoad } from "./ctx";
import { api } from "./api";

export type ViewState = { q: string; frozen: string | null; columns: string[] | null; pins?: string[]; top?: number;
  match?: "all" | "any" | "phrase"; exclude?: string; inCols?: string[]; messages?: boolean; groups?: { join: "and" | "or"; rules: any[] }[]; groupsJoin?: "and" | "or"; filters: any[]; sorts: { col: string; dir: string }[] };
type View = { name: string; state: ViewState };

/** A person's own named sets of filters, sorts and columns for one table. */
export default function SavedViews({ projectId, scope, current, onOpen }: { projectId: string; scope: string; current: () => ViewState; onOpen: (s: ViewState) => void }) {
  const { toast, ask, confirm } = useApp();
  const base = `/projects/${projectId}/views`;
  const views = useLoad<View[]>(() => api(`${base}?scope=${scope}`), [base, scope]);
  const run = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done); views.reload(); } catch (e: any) { toast(e.message); }
  };
  async function save() {
    const name = (await ask("Name this view", ""))?.trim();
    if (name) run(() => api(base, { method: "PUT", json: { scope, name, state: current() } }), `Saved “${name}”`);
  }
  async function remove(name: string) {
    if (await confirm("Only the saved view is deleted. No data changes.", { title: `Delete “${name}”?`, action: "Delete", danger: true }))
      run(() => api(`${base}?scope=${scope}&name=${encodeURIComponent(name)}`, { method: "DELETE" }), "View deleted");
  }
  return (
    <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
      <span className="small">Saved views:</span>
      {(views.data ?? []).map((v) => (
        <span key={v.name} className="chip cm-chip">
          <button type="button" className="linkish" onClick={() => onOpen(v.state)}>{v.name}</button>
          <button type="button" className="linkish" aria-label={`Delete view ${v.name}`} onClick={() => remove(v.name)}>×</button>
        </span>
      ))}
      <button type="button" className="btn sm" onClick={save}>Save this view</button>
    </div>
  );
}
