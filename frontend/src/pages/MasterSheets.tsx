import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, day } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import AskBox, { Asked } from "../AskBox";
import ProjectPicker from "../ProjectPicker";
import { Info, MasterView, RecordsPanel } from "./Records";

type Entry = { id: string; name: string; built: boolean; stale: boolean; spreadsheets: number; prospects: number; built_at: string | null; can_rebuild: boolean };

type Fld = { key: string; label: string };

/** What a column means: "Automatic" lets DataHub decide; the rest is the person's own choice for every column with that header. */
function Picker({ value, fields, disabled, onPick }: { value: string; fields: Fld[]; disabled: boolean; onPick: (v: string | null) => void }) {
  return (
    <select aria-label="What this column means" value={value} disabled={disabled} onChange={(e) => onPick(e.target.value || null)}>
      <option value="">Automatic</option>
      {fields.map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
      <option value="other">Keep under its own name</option>
      <option value="skip">Leave out</option>
    </select>
  );
}

/** The master sheet of one project, or of several together: all their spreadsheets and tabs merged into one view-only table. */
export default function MasterSheets() {
  const { toast, me } = useApp();
  const list = useLoad<Entry[]>(() => api("/master/projects"), []);
  const wanted = useSearchParams()[0].get("project"); // set when someone comes here from a project's menu
  const [chosen, setChosen] = useState<string[]>([]);
  const pid = chosen.length === 1 ? chosen[0] : "";             // one project: its own saved master sheet
  const many = chosen.length > 1 ? chosen.join(",") : "";       // several: combined when asked for
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<Info | null>(null);
  const [key, setKey] = useState(0);
  const [showMap, setShowMap] = useState(false);
  const [view, setView] = useState<MasterView>("people");
  useEffect(() => { if (!chosen.length && list.data?.length) setChosen([list.data.some((e) => e.id === wanted) ? wanted! : list.data[0].id]); }, [list.data, chosen.length, wanted]);
  const [asked, setAsked] = useState<Asked | null>(null);       // an answer's filters, waiting to be put on the table
  const canAsk = useLoad<{ ask: boolean }>(() => api("/config"), []).data?.ask;
  const cur = list.data?.find((e) => e.id === pid);
  const m = info?.master;

  // A master that is out of date is rebuilt by the server a few seconds after a change; look again until it is.
  useEffect(() => {
    if (!m?.stale) return;
    const t = window.setTimeout(() => { list.reload(); setKey((k) => k + 1); }, 6000);
    return () => window.clearTimeout(t);
  }, [m?.stale, key]); // eslint-disable-line react-hooks/exhaustive-deps

  async function choose(column: string, field: string | null) {
    setBusy(true);
    try { await api(`/projects/${pid}/master/columns`, { method: "PUT", json: { column, field } }); list.reload(); setKey((k) => k + 1); toast("Saved. The master sheet is updated."); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not save"); }
    finally { setBusy(false); }
  }

  async function rebuild() {
    setBusy(true);
    try { await api(`/projects/${pid}/master/rebuild`, { method: "POST" }); list.reload(); setKey((k) => k + 1); toast("Master sheet rebuilt"); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not rebuild"); }
    finally { setBusy(false); }
  }

  if (list.error && !list.data) return <div className="stack"><Status error={list.error} loading={false} /><div><button className="btn" onClick={list.reload}>Try again</button></div></div>;
  if (list.loading && !list.data) return <Status error="" loading />;
  if (!list.data?.length) return <div className="stack"><h1>Master sheets</h1><div className="card empty">No project you can see has a spreadsheet yet. When one is uploaded, its master sheet appears here.</div></div>;
  return (
    <div className="stack wide" style={{ gap: 14 }}>
      <h1>Master sheets</h1>
      <div className="row between" style={{ flexWrap: "wrap", gap: 10 }}>
        <div>
          <div className="sub" style={{ margin: 0 }}>Every spreadsheet and tab of a project, merged into one table. Repeated people are combined, and every message is kept. The original spreadsheets are not changed.</div>
        </div>
        <ProjectPicker items={list.data} chosen={chosen} onChoose={(ids) => { if (ids.join() !== chosen.join()) { setChosen(ids); setInfo(null); setAsked(null); setView("people"); setShowMap(false); } }} />
      </div>

      {wanted && !list.data.some((e) => e.id === wanted) && <div className="banner">That project has no spreadsheet yet, so it has no master sheet. Another project is shown.</div>}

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
              {me?.system_role === "admin" && m.built && <a className="btn sm" href={many ? `/api/master/combined/download?projects=${many}` : `/api/projects/${pid}/master/download`}>Download .xlsx</a>}
            </div>
          </div>
          {many && <div className="small">Combined from {chosen.length} projects. The “From project” column shows where each row came from.</div>}
          {m.note && <div className="error">{m.note}</div>}
          {m.built && m.stats && <div className="small">
            Read {m.stats.rows_read.toLocaleString()} rows · {m.stats.exact_copies_removed.toLocaleString()} exact copies removed · {m.stats.merged_rows.toLocaleString()} rows merged into the same {m.grain === "company" ? "company" : "person"}{m.stats.company_rows_attached > 0 && <> · company details added to its people from {m.stats.company_rows_attached.toLocaleString()} company rows</>}{m.stats.ignored_values > 0 && <> · {m.stats.ignored_values.toLocaleString()} values ignored (not a link, email or number where their column said so)</>}{m.stats.kept_apart > 0 && <> · {m.stats.kept_apart} shared numbers or emails did not merge different people</>}
            {m.stats.no_identity > 0 && <> · {m.stats.no_identity.toLocaleString()} rows left out (no name, email, phone or LinkedIn to tell them apart)</>}
            . People who only share a name are never merged.
          </div>}
          {m.built && (m.review?.length > 0 || m.left_out?.length > 0 || m.stats?.no_identity > 0) && (
            <details className="card pad" style={{ background: "var(--surface-2)" }}>
              <summary><strong>Needs a look</strong> <span className="small">· {m.review?.length ?? 0} {m.review?.length === 1 ? "column" : "columns"} DataHub is unsure about · {m.stats?.no_identity ?? 0} rows left out</span></summary>
              <div className="stack" style={{ gap: 10, marginTop: 10 }}>
                {m.review?.map((r: any) => (
                  <div key={r.key} className="row between" style={{ flexWrap: "wrap", gap: 8 }}>
                    <div>
                      <strong>{r.column}</strong> <span className="small">in {r.file} › {r.tab} · {r.field ? `read as ${r.field}` : "kept under its own name"} — {r.why}</span>
                      {r.samples.length > 0 && <div className="small">For example: {r.samples.join(" · ")}</div>}
                    </div>
                    {cur?.can_rebuild ? <Picker value="" fields={m.fields} disabled={busy} onPick={(v) => v && choose(r.column, v)} /> : <span className="small">{many ? "Change this in that project’s own master sheet" : "A project manager can fix this"}</span>}
                  </div>
                ))}
                {m.stats?.no_identity > 0 && (
                  <div>
                    <strong>{m.stats.no_identity} {m.stats.no_identity === 1 ? "row was" : "rows were"} left out</strong>
                    <div className="small">They have nothing to tell them apart (no name, company, email, phone or LinkedIn). If a column holds that, choose what it is above or in the list below.</div>
                    <div className="small" style={{ marginTop: 4 }}>{m.left_out.slice(0, 8).map((x: any) => `${x.file} › ${x.tab} #${x.row}${x.seen.length ? ` (${x.seen.join(", ")})` : ""}`).join(" · ")}{m.left_out.length > 8 && " …"}</div>
                  </div>
                )}
              </div>
            </details>
          )}
          {showMap && m.built && (
            <div className="scroll" style={{ maxHeight: 320 }}>
              <table><thead><tr><th>File › tab</th><th>Column</th><th>Merged into</th><th>Group</th>{cur?.can_rebuild && <th>Change</th>}</tr></thead>
                <tbody>{m.mapping.map((x: any, i: number) => <tr key={i}><td>{x.file} › {x.tab}</td><td>{x.column}{x.note && <div className="small">{x.note}</div>}</td><td>{x.field || <span className="small">{x.group === "Skipped" ? "left out" : "kept under its own name"}</span>}</td><td>{x.group}</td>{cur?.can_rebuild && <td>{x.column !== "(whole tab)" && <Picker value={x.choice} fields={m.fields} disabled={busy} onPick={(v) => choose(x.column, v)} />}</td>}</tr>)}</tbody></table>
            </div>
          )}
        </div>
      )}

      {m?.built && (m.companies > 0 || m.messages > 0) && (
        <div className="seg" style={{ alignSelf: "flex-start" }}>
          <button className={view === "people" ? "on" : ""} onClick={() => { setAsked(null); setView("people"); }}>People ({m.prospects.toLocaleString()})</button>
          {m.companies > 0 && <button className={view === "companies" ? "on" : ""} onClick={() => { setAsked(null); setView("companies"); }}>Companies ({m.companies.toLocaleString()})</button>}
          {m.companies > 0 && <button className={view === "firmographics" ? "on" : ""} onClick={() => { setAsked(null); setView("firmographics"); }}>Firmographics ({m.companies.toLocaleString()})</button>}
          {m.messages > 0 && <button className={view === "messages" ? "on" : ""} onClick={() => { setAsked(null); setView("messages"); }}>Messages ({m.messages.toLocaleString()})</button>}
        </div>
      )}

      {canAsk && m?.built && <AskBox projects={chosen} onAnswer={(a) => { setAsked(a); setView(a.view); }} />}

      {(pid || many) && <RecordsPanel key={`${pid || many}-${view}`} refresh={key} projectId={pid} projects={many} mode="master" view={view} onLoaded={setInfo} asked={asked?.view === view ? asked.state : null} onAsked={() => setAsked(null)} />}
    </div>
  );
}
