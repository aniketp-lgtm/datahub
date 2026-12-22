import { useState } from "react";
import { Link } from "react-router-dom";
import { api, day, size, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";

type Daily = { day: string; count: number }[];
type Data = {
  days: number;
  totals: { projects: number; active_projects: number; files: number; bytes: number; uploads_period: number; activity_period: number; refused_period: number };
  attention: { processing: number; rejected: number; open_duplicates: number; pending_requests: number; in_trash: number };
  uploads_per_day: Daily; activity_per_day: Daily;
  file_types: { type: string; count: number }[];
  projects: { id: string; name: string; files: number; bytes: number; last_upload: string | null }[];
  top_uploaders: { name: string; count: number }[];
  recent: { at: string; user: string; action: string; project: string | null; detail: string }[];
  people?: { active: number; inactive: number; by_role: Record<string, number> };
};
const TYPE: Record<string, string> = { spreadsheet: "Spreadsheets", presentation: "Presentations", pdf: "PDF", word: "Word", audio: "Audio" };
const ROLE: Record<string, string> = { admin: "Administrators", manager: "Managers", user: "Employees" };

function Chart({ data, label }: { data: Daily; label: string }) {
  const max = Math.max(1, ...data.map((d) => d.count));
  return (
    <div role="img" aria-label={`${label}: ${data.reduce((n, d) => n + d.count, 0)} in total, busiest day ${max}`}>
      <div className="chart">{data.map((d) => <i key={d.day} className={d.count ? "" : "zero"} style={{ height: d.count ? Math.max(4, (d.count / max) * 100) + "%" : "2px" }} title={`${day(d.day)}: ${d.count}`} />)}</div>
      <div className="chart-axis"><span>{day(data[0].day)}</span><span>Busiest day: {max}</span><span>{day(data[data.length - 1].day)}</span></div>
    </div>
  );
}

function Bars({ rows, fmt = (n: number) => String(n) }: { rows: { name: string; n: number; to?: string }[]; fmt?: (n: number) => string }) {
  const max = Math.max(1, ...rows.map((r) => r.n));
  if (!rows.length) return <div className="small">Nothing yet.</div>;
  return <>{rows.map((r) => (
    <div className="hbar" key={r.name}>
      <span className="nm" title={r.name}>{r.to ? <Link to={r.to}>{r.name}</Link> : r.name}</span>
      <span className="track"><b style={{ width: (r.n / max) * 100 + "%" }} /></span>
      <span className="num small">{fmt(r.n)}</span>
    </div>
  ))}</>;
}

export default function Dashboard() {
  const { me } = useApp();
  const [days, setDays] = useState(30);
  const d = useLoad<Data>(() => api(`/dashboard?days=${days}`), [days]);
  const t = d.data?.totals, a = d.data?.attention;
  const attn: [string, number, string][] = a ? [
    ["Possible duplicates to decide", a.open_duplicates, "/duplicates"],
    ["Access requests waiting", a.pending_requests, "/access"],
    ["Files still processing", a.processing, "/files"],
    ["Files rejected", a.rejected, "/files"],
    ["Items in the trash", a.in_trash, "/trash"],
  ] : [];
  return (
    <>
      <div className="row between">
        <div>
          <h1>Dashboard</h1>
          <div className="sub">{me.system_role === "admin" ? "All projects." : "The projects you manage."} Counts only; no file contents are shown here.</div>
        </div>
        <div className="seg" role="group" aria-label="Period">
          {[7, 30, 90].map((n) => <button key={n} className={days === n ? "on" : ""} aria-pressed={days === n} onClick={() => setDays(n)}>{n} days</button>)}
        </div>
      </div>
      <Status error={d.error} loading={d.loading && !d.data} />
      {d.data && t && a && (
        <>
          <div className="kpis">
            <div className="kpi"><div className="v num">{t.active_projects}</div><div className="l">Active projects{t.projects > t.active_projects ? ` (${t.projects - t.active_projects} archived)` : ""}</div></div>
            <div className="kpi"><div className="v num">{t.files}</div><div className="l">Files</div></div>
            <div className="kpi"><div className="v num">{size(t.bytes)}</div><div className="l">Storage used</div></div>
            <div className="kpi"><div className="v num">{t.uploads_period}</div><div className="l">Uploads, last {days} days</div></div>
            <div className="kpi"><div className="v num">{t.activity_period}</div><div className="l">Logged actions, last {days} days</div></div>
            <div className="kpi"><div className="v num" style={t.refused_period ? { color: "var(--bad)" } : undefined}>{t.refused_period}</div><div className="l">Refused attempts, last {days} days</div></div>
          </div>
          <div className="dash">
            <div className="card pad"><h2>Needs attention</h2>
              {attn.map(([label, n, to]) => <Link key={label} to={to} className="attn"><span>{label}</span><span className={"pill " + (n ? "warn" : "grey")}>{n}</span></Link>)}
            </div>
            <div className="card pad"><h2>Uploads per day</h2><Chart data={d.data.uploads_per_day} label="Uploads per day" /></div>
            <div className="card pad"><h2>Activity per day</h2><Chart data={d.data.activity_per_day} label="Logged actions per day" /></div>
            <div className="card pad"><h2>Storage by project</h2>
              <Bars rows={d.data.projects.map((p) => ({ name: p.name, n: p.bytes, to: `/projects/${p.id}` }))} fmt={size} />
            </div>
            <div className="card pad"><h2>Files by type</h2><Bars rows={d.data.file_types.map((x) => ({ name: TYPE[x.type] ?? x.type, n: x.count }))} /></div>
            <div className="card pad"><h2>Top uploaders, last {days} days</h2><Bars rows={d.data.top_uploaders.map((u) => ({ name: u.name, n: u.count }))} /></div>
            {d.data.people && (
              <div className="card pad"><h2>People</h2>
                <Bars rows={Object.entries(d.data.people.by_role).map(([r, n]) => ({ name: ROLE[r] ?? r, n }))} />
                <div className="small" style={{ marginTop: 8 }}>{d.data.people.active} active accounts{d.data.people.inactive ? `, ${d.data.people.inactive} deactivated` : ""}. <Link to="/users">Manage users</Link></div>
              </div>
            )}
          </div>
          <div className="card scroll">
            <div className="pad row between"><strong>Latest activity</strong><Link to="/audit">Open the audit log</Link></div>
            {d.data.recent.length === 0 ? <div className="empty">Nothing recorded yet.</div> : (
              <table>
                <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Project</th><th>Detail</th></tr></thead>
                <tbody>{d.data.recent.map((r, i) => <tr key={i}><td className="num">{when(r.at)}</td><td>{r.user}</td><td>{r.action.startsWith("Refused") ? <span className="pill bad">{r.action}</span> : r.action}</td><td>{r.project ?? ""}</td><td style={{ overflowWrap: "anywhere" }}>{r.detail}</td></tr>)}</tbody>
              </table>
            )}
          </div>
        </>
      )}
    </>
  );
}
