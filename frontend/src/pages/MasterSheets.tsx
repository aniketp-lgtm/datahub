import { useEffect, useState } from "react";
import { api, ApiError, day } from "../api";
import { useApp, useLoad } from "../ctx";
import { Info, RecordsPanel } from "./Records";

type Entry = { id: string; name: string; built: boolean; stale: boolean; spreadsheets: number; prospects: number; built_at: string | null; can_rebuild: boolean };

/** The master sheet of one project at a time: all its spreadsheets and tabs merged into one view-only table. */
export default function MasterSheets() {
  const { toast, me } = useApp();
  const list = useLoad<Entry[]>(() => api("/master/projects"), []);
  const [pid, setPid] = useState("");
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<Info | null>(null);
  const [key, setKey] = useState(0);
  const [showMap, setShowMap] = useState(false);
  useEffect(() => { if (!pid && list.data?.length) setPid(list.data[0].id); }, [list.data, pid]);
  const cur = list.data?.find((e) => e.id === pid);
  const m = info?.master;

  // A master that is out of date is rebuilt by the server a few seconds after a change; look again until it is.
  useEffect(() => {
    if (!m?.stale) return;
    const t = window.setTimeout(() => { list.reload(); setKey((k) => k + 1); }, 6000);
    return () => window.clearTimeout(t);
  }, [m?.stale, key]); // eslint-disable-line react-hooks/exhaustive-deps

  async function rebuild() {
    setBusy(true);
    try { await api(`/projects/${pid}/master/rebuild`, { method: "POST" }); list.reload(); setKey((k) => k + 1); toast("Master sheet rebuilt"); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not rebuild"); }
    finally { setBusy(false); }
  }

  if (list.loading) return <div className="card empty">Loading…</div>;
  if (!list.data?.length) return <div className="card empty">No project you can see has a spreadsheet yet. When one is uploaded, its master sheet appears here.</div>;
  return (
    <div className="stack" style={{ gap: 14 }}>
      <div className="row between" style={{ flexWrap: "wrap", gap: 10 }}>
        <div>
          <div className="sub" style={{ margin: 0 }}>Every spreadsheet and tab of a project, merged into one table. Repeated people are combined, and every message is kept. The original spreadsheets are not changed.</div>
        </div>
        <select aria-label="Project" value={pid} onChange={(e) => { setPid(e.target.value); setInfo(null); }}>
          {list.data.map((e) => <option key={e.id} value={e.id}>{e.name}{e.built ? ` (${e.prospects.toLocaleString()})` : " (building…)"}</option>)}
        </select>
      </div>

      {m && (
        <div className="card pad stack" style={{ gap: 8 }}>
          <div className="row between" style={{ flexWrap: "wrap", gap: 8 }}>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <span className="pill">View only</span>
              {m.built ? <span className="small">{m.prospects.toLocaleString()} {m.grain === "company" ? "companies" : "people"} · {m.messages.toLocaleString()} messages · from {m.sources.length} {m.sources.length === 1 ? "tab" : "tabs"} · built {day(m.built_at)}</span>
                : <span className="small">Building the master sheet… this takes a few seconds.</span>}
              {m.stale && m.built && <span className="pill">A spreadsheet changed: updating…</span>}
            </div>
            <div className="row" style={{ gap: 8 }}>
              {m.built && <button className="btn sm" onClick={() => setShowMap(!showMap)}>{showMap ? "Hide" : "How the columns were merged"}</button>}
              {cur?.can_rebuild && <button className="btn sm" disabled={busy} onClick={rebuild}>{busy ? "Building…" : "Rebuild now"}</button>}
              {me?.system_role === "admin" && m.built && <a className="btn sm" href={`/api/projects/${pid}/master/download`}>Download .xlsx</a>}
            </div>
          </div>
          {m.note && <div className="error">{m.note}</div>}
          {m.built && m.stats && <div className="small">
            Read {m.stats.rows_read.toLocaleString()} rows · {m.stats.exact_copies_removed.toLocaleString()} exact copies removed · {m.stats.merged_rows.toLocaleString()} rows merged into the same {m.grain === "company" ? "company" : "person"}
            {m.stats.no_identity > 0 && <> · {m.stats.no_identity.toLocaleString()} rows left out (no name, email, phone or LinkedIn to tell them apart)</>}
            . People who only share a name are never merged.
          </div>}
          {showMap && m.built && (
            <div className="scroll" style={{ maxHeight: 320 }}>
              <table><thead><tr><th>File › tab</th><th>Column</th><th>Merged into</th><th>Group</th></tr></thead>
                <tbody>{m.mapping.map((x: any, i: number) => <tr key={i}><td>{x.file} › {x.tab}</td><td>{x.column}{x.note && <div className="small">{x.note}</div>}</td><td>{x.field || <span className="small">{x.group === "Skipped" ? "left out" : "kept under its own name"}</span>}</td><td>{x.group}</td></tr>)}</tbody></table>
            </div>
          )}
        </div>
      )}

      {pid && <RecordsPanel key={`${pid}-${key}-${m?.built_at ?? ""}`} projectId={pid} mode="master" onLoaded={setInfo} />}
    </div>
  );
}
