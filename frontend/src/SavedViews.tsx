import { useApp } from "./ctx";
import { api } from "./api";

export type ViewState = { q: string; frozen: string | null; columns: string[] | null; pins?: string[]; top?: number;
  match?: "all" | "any" | "phrase"; exclude?: string; inCols?: string[]; messages?: boolean; groups?: { join: "and" | "or"; rules: any[] }[]; groupsJoin?: "and" | "or";
  highlights?: any[]; groupBy?: string | null; collapsed?: string[]; filters: any[]; sorts: { col: string; dir: string }[] };
export type View = { name: string; state: ViewState; shared: boolean; mine: boolean; partial: boolean; owner: string; by: string; can_delete: boolean };

type Props = { projects: string; scope: string; views: View[]; reload: () => void; current: () => ViewState; onOpen: (s: ViewState) => void };

/** Named sets of search, filters, sorts, grouping and highlights: a person's own, and the ones shared on the project. */
export default function SavedViews({ projects, scope, views, reload, current, onOpen }: Props) {
  const { toast, ask, confirm } = useApp();
  const url = `/views?projects=${projects}`;
  const run = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done); reload(); } catch (e: any) { toast(e.message); }
  };
  async function save() {
    const name = (await ask("Name this view", ""))?.trim();
    if (!name) return;
    const shared = !!views.find((v) => v.mine && v.name === name)?.shared;
    run(() => api(url, { method: "PUT", json: { scope, name, state: current(), shared } }), `Saved “${name}”`);
  }
  async function share(v: View) {
    if (!v.shared && !(await confirm("Everyone who can open this project will see the view. Each person only sees what their access allows.", { title: `Share “${v.name}”?`, action: "Share" }))) return;
    run(() => api(url, { method: "PUT", json: { scope, name: v.name, state: v.state, shared: !v.shared } }), v.shared ? "No longer shared" : "Shared with the project");
  }
  async function remove(v: View) {
    if (await confirm(v.shared ? "It is removed for everyone on the project. No data changes." : "Only the saved view is deleted. No data changes.", { title: `Delete “${v.name}”?`, action: "Delete", danger: true }))
      run(() => api(`${url}&scope=${scope}&name=${encodeURIComponent(v.name)}&owner=${v.owner}`, { method: "DELETE" }), "View deleted");
  }
  return (
    <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
      <span className="small">Saved views:</span>
      {views.map((v) => (
        <span key={`${v.owner}-${v.name}`} className="chip cm-chip">
          <button type="button" className="linkish" title={v.partial ? "Parts that need access to contact details are left out" : undefined}
            onClick={() => { onOpen(v.state); if (v.partial) toast("Parts of this view need access to contact details and were left out"); }}>{v.name}</button>
          {!v.mine && <span className="small">shared by {v.by}</span>}
          {v.mine && <button type="button" className="linkish small" onClick={() => share(v)}>{v.shared ? "Shared ✓" : "Share"}</button>}
          {v.can_delete && <button type="button" className="linkish" aria-label={`Delete view ${v.name}`} onClick={() => remove(v)}>×</button>}
        </span>
      ))}
      <button type="button" className="btn sm" onClick={save}>Save this view</button>
    </div>
  );
}
