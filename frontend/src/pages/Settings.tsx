import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { api, day, Prefs, setFormat, when } from "../api";
import { Status, useApp, useLoad } from "../ctx";
import { applyTheme, Theme } from "../theme";
import { Avatar, Icon } from "../ui";
import { NoticeBody, NoticeData } from "./Notice";

type Profile = { id: string; email: string; name: string; department: string; job_title: string; phone: string; system_role: string; role_label: string;
  is_project_manager: boolean; status: string; created_at: string; avatar: number | null };
type Data = { profile: Profile; prefs: Prefs; timezones: string[]; admins: { name: string; email: string }[];
  security: { password_changed_at: string | null; last_login_at: string | null; previous_login_at: string | null; min_password: number } };
type Section = { data: Data; reload: () => void };

const SECTIONS: [string, string, string][] = [
  ["profile", "My profile", "users"], ["security", "Account security", "access"], ["appearance", "Appearance and preferences", "eye"],
  ["access", "Access and permissions", "projects"], ["notifications", "Notifications", "bell"], ["account", "Account information", "files"], ["privacy", "Privacy and data", "audit"],
];

/** Warns before leaving with unsaved changes: closing the tab, or following any link in the site. */
function useUnsavedGuard(dirty: boolean) {
  const { confirm } = useApp();
  const navigate = useNavigate();
  useEffect(() => {
    if (!dirty) return;
    const beforeUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    const click = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest?.("a[href]") as HTMLAnchorElement | null;
      if (!a || a.target === "_blank" || e.metaKey || e.ctrlKey || e.shiftKey || a.origin !== location.origin) return;
      if (a.pathname + a.search === location.pathname + location.search) return;
      e.preventDefault(); e.stopPropagation();
      confirm("You have changes that are not saved. If you leave now they will be lost.", { title: "Leave without saving?", action: "Leave", danger: true })
        .then((ok) => { if (ok) navigate(a.pathname + a.search); });
    };
    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("click", click, true);
    return () => { window.removeEventListener("beforeunload", beforeUnload); document.removeEventListener("click", click, true); };
  }, [dirty, confirm, navigate]);
}

function Head({ title, children }: { title: string; children: ReactNode }) {
  return <div className="shead"><h2>{title}</h2><p>{children}</p></div>;
}

export default function Settings() {
  const data = useLoad<Data>(() => api("/settings"), []);
  return (
    <>
      <div><h1>Settings</h1><div className="sub">Your profile, sign-in, appearance and what you can reach in DataHub.</div></div>
      <div className="settings">
        <nav className="snav" aria-label="Settings sections">
          {SECTIONS.map(([to, label, icon]) => <NavLink key={to} to={`/settings/${to}`} className={({ isActive }) => (isActive ? "on" : "")}><Icon name={icon} size={16} />{label}</NavLink>)}
        </nav>
        <div className="spane">
          <Status error={data.error} loading={data.loading && !data.data} />
          {data.data && (
            <Routes>
              <Route index element={<Navigate to="profile" replace />} />
              <Route path="profile" element={<ProfileSection data={data.data} reload={data.reload} />} />
              <Route path="security" element={<SecuritySection data={data.data} reload={data.reload} />} />
              <Route path="appearance" element={<AppearanceSection data={data.data} reload={data.reload} />} />
              <Route path="access" element={<AccessSection />} />
              <Route path="notifications" element={<NotificationsSection data={data.data} reload={data.reload} />} />
              <Route path="account" element={<AccountSection data={data.data} reload={data.reload} />} />
              <Route path="privacy" element={<PrivacySection />} />
              <Route path="*" element={<Navigate to="/settings/profile" replace />} />
            </Routes>
          )}
        </div>
      </div>
    </>
  );
}

/* ---------- 1. profile ---------- */

function ProfileSection({ data, reload }: Section) {
  const { toast, refreshMe } = useApp();
  const p = data.profile;
  const [form, setForm] = useState({ name: p.name, job_title: p.job_title, phone: p.phone, department: p.department });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [pic, setPic] = useState<{ file: File; url: string } | null>(null);
  const [picError, setPicError] = useState("");
  const [picBusy, setPicBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const isAdmin = p.system_role === "admin";
  const dirty = form.name !== p.name || form.job_title !== p.job_title || form.phone !== p.phone || form.department !== p.department || !!pic;
  useUnsavedGuard(dirty);
  useEffect(() => () => { if (pic) URL.revokeObjectURL(pic.url); }, [pic]);

  const choose = (file?: File) => {
    setPicError("");
    if (!file) return;
    if (!["image/png", "image/jpeg"].includes(file.type)) return setPicError("Choose a PNG or JPG picture.");
    if (file.size > 2 * 1024 * 1024) return setPicError("The picture is larger than 2 MB. Choose a smaller one.");
    setPic({ file, url: URL.createObjectURL(file) });
  };
  const savePic = async () => {
    if (!pic) return;
    setPicBusy(true); setPicError("");
    try {
      const f = new FormData(); f.append("file", pic.file);
      await api("/settings/avatar", { method: "POST", form: f });
      setPic(null); toast("Profile picture saved."); reload(); refreshMe();
    } catch (e: any) { setPicError(e.message); } finally { setPicBusy(false); }
  };
  const removePic = async () => {
    setPicBusy(true);
    try { await api("/settings/avatar", { method: "DELETE" }); setPic(null); toast("Profile picture removed."); reload(); refreshMe(); }
    catch (e: any) { setPicError(e.message); } finally { setPicBusy(false); }
  };
  const save = async (e: FormEvent) => {
    e.preventDefault(); setError(""); setSaving(true);
    try {
      await api("/settings/profile", { method: "PATCH", json: isAdmin ? form : { name: form.name, job_title: form.job_title, phone: form.phone } });
      toast("Profile saved."); reload(); refreshMe();
    } catch (err: any) { setError(err.message); } finally { setSaving(false); }
  };

  return (
    <section className="sect">
      <Head title="My profile">How you appear to colleagues in DataHub.</Head>
      <div className="card">
        <div className="pad profile-head">
          <Avatar name={form.name || p.name} version={p.avatar} size={80} src={pic?.url} />
          <div className="stack" style={{ gap: 8, minWidth: 0 }}>
            <div><strong>Profile picture</strong><div className="small">{pic ? `Preview of ${pic.file.name}. It is not saved until you save it.` : "PNG or JPG, up to 2 MB. It is cropped to a square."}</div></div>
            <div className="row">
              <input ref={input} type="file" accept="image/png,image/jpeg" hidden aria-label="Choose a picture" onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }} />
              {pic ? (
                <>
                  <button className="btn pri sm" onClick={savePic} disabled={picBusy}>{picBusy ? "Saving…" : "Save picture"}</button>
                  <button className="btn sm" onClick={() => { setPic(null); setPicError(""); }} disabled={picBusy}>Cancel</button>
                </>
              ) : (
                <>
                  <button className="btn sm" onClick={() => input.current?.click()}>{p.avatar ? "Replace picture" : "Upload picture"}</button>
                  {p.avatar && <button className="btn danger sm" onClick={removePic} disabled={picBusy}>Remove</button>}
                </>
              )}
            </div>
            {picError && <div className="error" role="alert">{picError}</div>}
          </div>
        </div>
      </div>

      <form className="card" onSubmit={save}>
        <div className="pad">
          <div className="fgrid">
            <label className="field">Full name<input type="text" value={form.name} maxLength={200} required onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field">Job title<input type="text" value={form.job_title} maxLength={200} placeholder="For example, Site engineer" onChange={(e) => setForm({ ...form, job_title: e.target.value })} /></label>
            <label className="field">Contact number<input type="text" inputMode="tel" value={form.phone} maxLength={40} pattern="[0-9+\(\)\s.\-]*" title="Digits, spaces and + ( ) - ." placeholder="+351 …" onChange={(e) => setForm({ ...form, phone: e.target.value })} /></label>
            <label className="field">Email<input type="email" value={p.email} disabled /><span className="hint"><Icon name="access" size={13} />Used to sign in. Ask an administrator to change it.</span></label>
            {isAdmin
              ? <label className="field">Department<input type="text" value={form.department} maxLength={200} onChange={(e) => setForm({ ...form, department: e.target.value })} /></label>
              : <label className="field">Department<input type="text" value={p.department || "Not set"} disabled /><span className="hint"><Icon name="access" size={13} />Set by an administrator.</span></label>}
            <label className="field">Role<input type="text" value={p.role_label + (p.is_project_manager && p.system_role === "user" ? " · project manager" : "")} disabled /><span className="hint"><Icon name="access" size={13} />Set by an administrator.</span></label>
          </div>
          {error && <div className="error" role="alert" style={{ marginTop: 16 }}>{error}</div>}
        </div>
        <div className="sfoot">
          <span className="small">{dirty ? "You have unsaved changes." : "All changes saved."}</span>
          <span className="row">
            <button type="button" className="btn" disabled={!dirty || saving} onClick={() => { setForm({ name: p.name, job_title: p.job_title, phone: p.phone, department: p.department }); setPic(null); setError(""); }}>Cancel</button>
            <button className="btn pri" disabled={!(form.name !== p.name || form.job_title !== p.job_title || form.phone !== p.phone || form.department !== p.department) || saving || !form.name.trim()}>{saving ? "Saving…" : "Save changes"}</button>
          </span>
        </div>
      </form>
    </section>
  );
}

/* ---------- 2. security ---------- */

function strength(pw: string): { score: number; label: string } {
  let s = 0;
  if (pw.length >= 10) s++;
  if (pw.length >= 14) s++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
  if (/\d/.test(pw)) s++;
  if (/[^A-Za-z0-9]/.test(pw) || pw.split(/\s+/).length >= 3) s++;
  if (!pw) return { score: 0, label: "" };
  const score = Math.min(4, Math.max(1, s - (pw.length < 10 ? 1 : 0)));
  return { score, label: ["", "Weak", "Fair", "Good", "Strong"][score]! };
}

function PasswordField({ label, value, onChange, auto, hint }: { label: string; value: string; onChange: (v: string) => void; auto: string; hint?: ReactNode }) {
  const [show, setShow] = useState(false);
  return (
    <label className="field">{label}
      <span className="pwbox">
        <input type={show ? "text" : "password"} value={value} autoComplete={auto} maxLength={200} onChange={(e) => onChange(e.target.value)} />
        <button type="button" className="iconbtn" aria-label={show ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`} aria-pressed={show} onClick={() => setShow(!show)}><Icon name={show ? "eyeoff" : "eye"} size={16} /></button>
      </span>
      {hint}
    </label>
  );
}

function SecuritySection({ data, reload }: Section) {
  const { toast, refreshMe, confirm } = useApp();
  const [f, setF] = useState({ current: "", next: "", again: "" });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const min = data.security.min_password;
  const st = strength(f.next);
  const rules: [string, boolean][] = [
    [`At least ${min} characters`, f.next.length >= min],
    ["Different from your current password", !!f.next && f.next !== f.current],
    ["Matches the confirmation", !!f.next && f.next === f.again],
  ];
  const dirty = !!(f.current || f.next || f.again);
  const valid = !!f.current && rules.every(([, ok]) => ok);
  useUnsavedGuard(dirty);

  const submit = async (e: FormEvent) => {
    e.preventDefault(); setError("");
    if (!valid) return;
    const ok = await confirm("Your password will change now. You stay signed in here, and every other device is signed out.", { title: "Change your password?", action: "Change password" });
    if (!ok) return;
    setSaving(true);
    try {
      await api("/settings/password", { method: "POST", json: { current: f.current, new: f.next } });
      setF({ current: "", next: "", again: "" });
      toast("Password changed. Other devices were signed out."); reload(); refreshMe();
    } catch (err: any) { setError(err.message); } finally { setSaving(false); }
  };
  const signOutOthers = async () => {
    if (!(await confirm("Every other browser or device where you are signed in will have to sign in again. This device stays signed in.", { title: "Sign out of other devices?", action: "Sign out others", danger: true }))) return;
    try { await api("/settings/sign-out-others", { method: "POST" }); toast("Signed out of all other devices."); } catch (e: any) { toast(e.message); }
  };

  return (
    <section className="sect">
      <Head title="Account security">Change your password and see how your account has been used.</Head>
      <form className="card" onSubmit={submit}>
        <div className="pad stack" style={{ gap: 16 }}>
          <h3>Change password</h3>
          <div className="fgrid one">
            <PasswordField label="Current password" value={f.current} onChange={(v) => setF({ ...f, current: v })} auto="current-password" />
            <PasswordField label="New password" value={f.next} onChange={(v) => setF({ ...f, next: v })} auto="new-password"
              hint={f.next ? <span className="meter" data-score={st.score} role="status"><span className="bars"><i /><i /><i /><i /></span><span>{st.label}</span></span> : undefined} />
            <PasswordField label="Confirm new password" value={f.again} onChange={(v) => setF({ ...f, again: v })} auto="new-password" />
          </div>
          <ul className="rules" aria-label="Password requirements">
            {rules.map(([t, ok]) => <li key={t} className={ok ? "ok" : ""}><Icon name={ok ? "check" : "cross"} size={14} />{t}<span className="sr">{ok ? " – met" : " – not met yet"}</span></li>)}
          </ul>
          <div className="small">A long phrase of several words is both stronger and easier to remember than a short, complicated one.</div>
          {error && <div className="error" role="alert">{error}</div>}
        </div>
        <div className="sfoot">
          <span className="small">{dirty ? "You have unsaved changes." : ""}</span>
          <span className="row">
            <button type="button" className="btn" disabled={!dirty || saving} onClick={() => { setF({ current: "", next: "", again: "" }); setError(""); }}>Cancel</button>
            <button className="btn pri" disabled={!valid || saving}>{saving ? "Changing…" : "Change password"}</button>
          </span>
        </div>
      </form>

      <div className="card">
        <div className="pad"><h3>Sign-in activity</h3></div>
        <dl className="dl">
          <div><dt>Last password change</dt><dd>{data.security.password_changed_at ? when(data.security.password_changed_at) : "Not changed since the account was set up"}</dd></div>
          <div><dt>Signed in this session</dt><dd>{data.security.last_login_at ? when(data.security.last_login_at) : "Not recorded"}</dd></div>
          <div><dt>Sign-in before that</dt><dd>{data.security.previous_login_at ? when(data.security.previous_login_at) : "None recorded"}</dd></div>
          <div><dt>Two-factor authentication</dt><dd>Not available yet</dd></div>
        </dl>
        <div className="sfoot">
          <span className="small">Signed in somewhere you no longer use, or on a shared computer?</span>
          <button className="btn danger" onClick={signOutOthers}>Sign out of other devices</button>
        </div>
      </div>
    </section>
  );
}

/* ---------- 3. appearance and preferences ---------- */

const THEMES: [Theme, string, string][] = [["light", "Light", "Bright surfaces. Best in a well-lit room."], ["dark", "Dark", "Dim surfaces that are easier on the eyes at night."], ["system", "System default", "Follows your device's appearance setting."]];

function AppearanceSection({ data }: Section) {
  const { me, toast, refreshMe } = useApp();
  const [p, setP] = useState<Prefs>(me.prefs);
  const [error, setError] = useState("");
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const change = async (patch: Partial<Prefs>, what: string) => {
    const before = p, next = { ...p, ...patch };
    setP(next); setError("");
    if (patch.theme) applyTheme(patch.theme);   // takes effect at once
    setFormat(next);
    try {
      await api("/settings/preferences", { method: "PUT", json: { theme: next.theme, timezone: next.timezone, date_format: next.date_format, time_format: next.time_format } });
      refreshMe(); toast(`${what} saved.`);
    } catch (e: any) {
      setP(before); setFormat(before); if (patch.theme) applyTheme(before.theme);
      setError(e.message);
    }
  };
  const sample = new Date().toISOString();

  return (
    <section className="sect">
      <Head title="Appearance and preferences">These apply as soon as you choose them and follow you to any device you sign in on.</Head>
      <div className="card">
        <div className="pad stack" style={{ gap: 14 }}>
          <h3 id="theme-h">Theme</h3>
          <div className="themes" role="radiogroup" aria-labelledby="theme-h">
            {THEMES.map(([id, label, text]) => (
              <label key={id} className={"theme" + (p.theme === id ? " on" : "")}>
                <input type="radio" name="theme" value={id} checked={p.theme === id} onChange={() => change({ theme: id }, "Theme")} />
                <span className={"swatch " + id} aria-hidden="true"><i /><i /><i /></span>
                <span className="tname">{label}{p.theme === id && <Icon name="check" size={14} />}</span>
                <span className="small">{text}</span>
              </label>
            ))}
          </div>
        </div>
      </div>
      <div className="card">
        <div className="pad stack" style={{ gap: 16 }}>
          <h3>Time and dates</h3>
          <div className="fgrid">
            <label className="field">Time zone
              <select value={p.timezone} onChange={(e) => change({ timezone: e.target.value }, "Time zone")}>
                <option value="">Browser default ({browserZone})</option>
                {data.timezones.map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
              </select>
            </label>
            <label className="field">Date format
              <select value={p.date_format} onChange={(e) => change({ date_format: e.target.value as Prefs["date_format"] }, "Date format")}>
                <option value="dmy">Day, month, year (21 Dec 2026)</option>
                <option value="mdy">Month, day, year (Dec 21, 2026)</option>
                <option value="ymd">Year-month-day (2026-12-21)</option>
              </select>
            </label>
            <label className="field">Clock
              <select value={p.time_format} onChange={(e) => change({ time_format: e.target.value as Prefs["time_format"] }, "Clock")}>
                <option value="24h">24-hour (14:30)</option>
                <option value="12h">12-hour (2:30 PM)</option>
              </select>
            </label>
          </div>
          <div className="small">Right now this reads: <strong>{when(sample)}</strong> (dates elsewhere on the site look like this too).</div>
          {error && <div className="error" role="alert">{error}</div>}
        </div>
      </div>
    </section>
  );
}

/* ---------- 4. access and permissions (read only) ---------- */

type Can = { key: string; label: string; on: boolean; note: string };
type MyAccess = { role: string; is_project_manager: boolean; status: string; department: string; created_at: string; can_request: boolean;
  projects: { id: string; name: string; description: string; archived: boolean; group: string; role: string; granted_at: string | null; via: string; can: Can[] }[];
  requests: { id: string; project: string; level: string; reason: string; status: string; created_at: string; decided_at: string | null }[] };
const LEGEND: [string, string][] = [
  ["View", "Can view project information and search its files."], ["Download", "Can download project files and earlier versions."],
  ["Upload", "Can add files and new versions to the project."], ["Edit", "Can rename, tag and move files. Members can do this to their own uploads; project managers to any file."],
  ["Delete", "Can move files to the trash (restorable for 30 days). Only administrators delete permanently."], ["Manage", "Can give access to people below their role and decide access requests."],
];

function AccessSection() {
  const { toast } = useApp();
  const a = useLoad<MyAccess>(() => api("/settings/access"), []);
  const open = useLoad<{ id: string; name: string; pending: boolean }[]>(() => api("/projects/requestable"), []);
  const [req, setReq] = useState({ project_id: "", level: "view", reason: "" });
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  useUnsavedGuard(!!req.reason.trim());
  const choices = (open.data ?? []).filter((r) => !r.pending);
  const send = async (e: FormEvent) => {
    e.preventDefault(); setError(""); setSending(true);
    try {
      await api("/access-requests", { method: "POST", json: req });
      setReq({ project_id: "", level: "view", reason: "" }); toast("Request sent. You will be notified when it is decided.");
      a.reload(); open.reload();
    } catch (err: any) { setError(err.message); } finally { setSending(false); }
  };
  const d = a.data;
  const statusPill = (s: string) => <span className={"pill " + (s === "approved" ? "good" : s === "declined" ? "bad" : "warn")}>{s[0]!.toUpperCase() + s.slice(1)}</span>;

  return (
    <section className="sect">
      <Head title="Access and permissions">What you can reach in DataHub and what you can do there.</Head>
      <Status error={a.error} loading={a.loading && !a.data} />
      {d && (
        <>
          <div className="notice"><Icon name="access" size={16} /><span>Access is managed by the system administrator and project managers. You can see it here but not change it. If you need more, send a request below and it will be decided by the people who manage the project.</span></div>
          <div className="card">
            <dl className="dl">
              <div><dt>Account role</dt><dd>{d.role}{d.is_project_manager && d.role === "Employee" ? " · project manager" : ""}</dd></div>
              <div><dt>Department</dt><dd>{d.department || "Not set"}</dd></div>
              <div><dt>Account status</dt><dd><span className="pill good">{d.status}</span></dd></div>
              <div><dt>Account created</dt><dd>{day(d.created_at)}</dd></div>
            </dl>
          </div>

          <div className="card scroll">
            <div className="pad"><h3>Your projects</h3><div className="small">{d.projects.length} {d.projects.length === 1 ? "project" : "projects"} you can open.</div></div>
            {d.projects.length === 0 ? <div className="empty">You do not have access to any project yet. Request access below.</div> : (
              <table>
                <thead><tr><th>Project</th><th>Status</th><th>Your role</th><th>Access since</th><th>What you can do</th></tr></thead>
                <tbody>
                  {d.projects.map((p) => (
                    <tr key={p.id}>
                      <td><div style={{ fontWeight: 600 }}>{p.name}</div><div className="small">{p.description || p.group}</div></td>
                      <td><span className={"pill " + (p.archived ? "grey" : "good")}>{p.archived ? "Archived" : "Active"}</span></td>
                      <td><span className="pill">{p.role}</span></td>
                      <td>{p.granted_at ? day(p.granted_at) : <span className="small">{p.via}</span>}</td>
                      <td><div className="perms">{p.can.map((c) => (
                        <span key={c.key} className={"perm " + (c.on ? "on" : "off")} title={c.on ? c.note : `Not allowed. ${c.note}`}>
                          <Icon name={c.on ? "check" : "cross"} size={12} />{c.label}<span className="sr">{c.on ? " – allowed" : " – not allowed"}</span>
                        </span>))}</div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <div className="card scroll">
            <div className="pad"><h3>What each permission means</h3></div>
            <table>
              <thead><tr><th>Permission</th><th>Description</th></tr></thead>
              <tbody>{LEGEND.map(([k, v]) => <tr key={k}><td style={{ fontWeight: 600 }}>{k}</td><td>{v}</td></tr>)}</tbody>
            </table>
          </div>

          {d.can_request ? (
            <div className="card">
              <form className="pad stack" style={{ gap: 14 }} onSubmit={send}>
                <div><h3>Request additional access</h3><div className="small">Nothing changes until someone who manages the project approves it.</div></div>
                {choices.length === 0 ? <div className="small">There is no other project you could ask for right now.</div> : (
                  <>
                    <div className="fgrid">
                      <label className="field">Project<select value={req.project_id} onChange={(e) => setReq({ ...req, project_id: e.target.value })} required>
                        <option value="">Choose a project…</option>{choices.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
                      <label className="field">Access level needed<select value={req.level} onChange={(e) => setReq({ ...req, level: e.target.value })}>
                        <option value="view">View – see and download files</option><option value="upload">Upload – also add files</option></select></label>
                    </div>
                    <label className="field">Reason<textarea rows={3} maxLength={500} required minLength={5} value={req.reason} placeholder="What do you need it for?" onChange={(e) => setReq({ ...req, reason: e.target.value })} style={{ height: "auto", padding: 10 }} /></label>
                    {error && <div className="error" role="alert">{error}</div>}
                    <div><button className="btn pri" disabled={sending || !req.project_id || req.reason.trim().length < 5}>{sending ? "Sending…" : "Send request"}</button></div>
                  </>
                )}
              </form>
            </div>
          ) : null}

          {d.can_request && (
            <div className="card scroll">
              <div className="pad"><h3>Your requests</h3></div>
              {d.requests.length === 0 ? <div className="empty">You have not asked for access to anything.</div> : (
                <table>
                  <thead><tr><th>Project</th><th>Level</th><th>Reason</th><th>Sent</th><th>Status</th></tr></thead>
                  <tbody>{d.requests.map((r) => (
                    <tr key={r.id}><td style={{ fontWeight: 600 }}>{r.project}</td><td>{r.level === "upload" ? "Upload" : "View"}</td><td>{r.reason || <span className="small">No reason given</span>}</td>
                      <td className="num">{when(r.created_at)}</td><td>{statusPill(r.status)}{r.decided_at && <div className="small">{day(r.decided_at)}</div>}</td></tr>))}</tbody>
                </table>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

/* ---------- 5. notifications ---------- */

function Switch({ on, onChange, label, locked }: { on: boolean; onChange?: (v: boolean) => void; label: string; locked?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={locked} className={"switch" + (on ? " on" : "")} onClick={() => onChange?.(!on)}><i /></button>;
}

function NotificationsSection({ data }: Section) {
  const { me, toast, refreshMe } = useApp();
  const [n, setN] = useState({ access: me.prefs.notify_access, files: me.prefs.notify_files });
  const [error, setError] = useState("");
  const set = async (patch: Partial<typeof n>) => {
    const before = n, next = { ...n, ...patch };
    setN(next); setError("");
    try { await api("/settings/notifications", { method: "PUT", json: next }); refreshMe(); toast("Notification preferences saved."); }
    catch (e: any) { setN(before); setError(e.message); }
  };
  void data;
  const rows: [string, string, boolean, ((v: boolean) => void) | undefined, boolean][] = [
    ["Access updates", "When your access to a project is granted, changed or removed, and when an access request you sent is decided. If you manage projects, also when someone asks for access.", n.access, (v) => set({ access: v }), false],
    ["File checks", "When an uploaded file looks like a duplicate of another, or a spreadsheet has columns to match to the client model.", n.files, (v) => set({ files: v }), false],
    ["Account security", "When your password is changed. These cannot be switched off.", true, undefined, true],
  ];
  return (
    <section className="sect">
      <Head title="Notifications">Choose what appears under the bell. Changes apply straight away.</Head>
      <div className="card">
        <ul className="toggles">
          {rows.map(([t, d, on, fn, locked]) => (
            <li key={t}><div><strong>{t}</strong>{locked && <span className="pill grey" style={{ marginLeft: 8 }}>Always on</span>}<div className="small">{d}</div></div><Switch on={on} onChange={fn} label={t} locked={locked} /></li>
          ))}
        </ul>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="small">Notifications are shown inside DataHub only. Email notifications are not available on this setup.</div>
    </section>
  );
}

/* ---------- 6. account information ---------- */

function AccountSection({ data }: Section) {
  const p = data.profile;
  return (
    <section className="sect">
      <Head title="Account information">The details held about your account. Email, role and department are managed by an administrator.</Head>
      <div className="card">
        <dl className="dl">
          <div><dt>Full name</dt><dd>{p.name}</dd></div>
          <div><dt>Email</dt><dd>{p.email}</dd></div>
          <div><dt>Role</dt><dd>{p.role_label}{p.is_project_manager && p.system_role === "user" ? " · project manager" : ""}</dd></div>
          <div><dt>Department</dt><dd>{p.department || "Not set"}</dd></div>
          <div><dt>Status</dt><dd><span className="pill good">{p.status}</span></dd></div>
          <div><dt>Account created</dt><dd>{day(p.created_at)}</dd></div>
          <div><dt>Last sign-in</dt><dd>{data.security.last_login_at ? when(data.security.last_login_at) : "Not recorded"}</dd></div>
          <div><dt>Account reference</dt><dd className="num">{p.id.slice(0, 8).toUpperCase()}</dd></div>
        </dl>
      </div>
      <div className="card">
        <div className="pad stack" style={{ gap: 10 }}>
          <div><h3>Need help with your account?</h3><div className="small">Administrators can change your email, role, department and project access, and can reset your password if you are locked out.</div></div>
          {data.admins.length === 0 ? <div className="small">No administrator is listed.</div> : (
            <ul className="contacts-list">{data.admins.map((a) => <li key={a.email}><span>{a.name}</span><a href={`mailto:${a.email}`}>{a.email}</a></li>)}</ul>
          )}
        </div>
      </div>
    </section>
  );
}

/* ---------- 7. privacy and data ---------- */

type PReq = { id: string; ref: string; kind: string; subject: string; status: string; created_at: string; due_at: string; resolution: string; overdue: boolean };

function PrivacySection() {
  const { toast, confirm } = useApp();
  const notice = useLoad<NoticeData>(() => api("/privacy/notice"), []);
  const reqs = useLoad<PReq[]>(() => api("/privacy/requests"), []);
  const [g, setG] = useState({ subject: "", body: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showNotice, setShowNotice] = useState(false);
  useUnsavedGuard(!!(g.subject || g.body));
  const hasErasure = (reqs.data ?? []).some((r) => r.kind === "erasure" && r.status === "open");

  const download = async () => {
    try {
      const res = await fetch("/api/privacy/my-data", { credentials: "same-origin" });
      if (!res.ok) throw new Error("Could not prepare your data");
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a"); a.href = url; a.download = "my-datahub-data.json"; a.click(); URL.revokeObjectURL(url);
      toast("Your data was downloaded.");
    } catch (e: any) { toast(e.message); }
  };
  const erase = async () => {
    if (!(await confirm("This withdraws your consent and asks an administrator to erase your account and personal details. Files you uploaded stay, under the name \"Deleted user\". You will keep access until they act on it.", { title: "Delete my account and data?", action: "Send request", danger: true }))) return;
    try { await api("/privacy/requests", { method: "POST", json: { kind: "erasure" } }); toast("Request sent."); reqs.reload(); } catch (e: any) { toast(e.message); }
  };
  const complain = async (e: FormEvent) => {
    e.preventDefault(); setError(""); setBusy(true);
    try { const r = await api("/privacy/requests", { method: "POST", json: { kind: "grievance", ...g } }); setG({ subject: "", body: "" }); toast(`Sent. Your reference is ${r.ref}.`); reqs.reload(); }
    catch (err: any) { setError(err.message); } finally { setBusy(false); }
  };
  const n = notice.data;
  return (
    <section className="sect">
      <Head title="Privacy and data">What DataHub keeps about you, and what you can ask for.</Head>
      <Status error={notice.error} loading={notice.loading && !n} />
      {n && (
        <div className="card">
          <dl className="dl">
            <div><dt>Privacy notice you accepted</dt><dd>{n.accepted_version ? `Version ${n.accepted_version}, ${n.accepted_at ? when(n.accepted_at) : ""}` : "Not yet"}</dd></div>
            <div><dt>Answers within</dt><dd>{n.response_days} days</dd></div>
          </dl>
          <div className="sfoot"><span className="small">The notice explains what is kept, why, for how long and who sees it.</span><button className="btn" onClick={() => setShowNotice(!showNotice)}>{showNotice ? "Hide the notice" : "Read the notice"}</button></div>
          {showNotice && <div className="pad" style={{ borderTop: "1px solid var(--line)" }}><NoticeBody n={n} /></div>}
        </div>
      )}
      <div className="card">
        <ul className="toggles">
          <li><div><strong>Download my data</strong><div className="small">A file with your account details, access, activity and anything held about you. It never includes your password.</div></div><button className="btn" onClick={download}>Download</button></li>
          <li><div><strong>Withdraw consent and delete my account</strong><div className="small">An administrator erases your personal details. Files you uploaded stay, under "Deleted user".</div></div>
            <button className="btn danger" disabled={hasErasure} onClick={erase}>{hasErasure ? "Request open" : "Request deletion"}</button></li>
        </ul>
      </div>
      <form className="card" onSubmit={complain}>
        <div className="pad stack" style={{ gap: 14 }}>
          <div><h3>Make a complaint about how your data is handled</h3><div className="small">You get a reference number and an answer within {n?.response_days ?? 30} days. Corrections to your own details can be made in My profile.</div></div>
          <label className="field">Title<input type="text" value={g.subject} maxLength={200} onChange={(e) => setG({ ...g, subject: e.target.value })} /></label>
          <label className="field">What happened<textarea rows={4} maxLength={2000} value={g.body} onChange={(e) => setG({ ...g, body: e.target.value })} style={{ height: "auto", padding: 10 }} /></label>
          {error && <div className="error" role="alert">{error}</div>}
          <div><button className="btn pri" disabled={busy || g.subject.trim().length < 3 || g.body.trim().length < 10}>{busy ? "Sending…" : "Send complaint"}</button></div>
        </div>
      </form>
      <div className="card scroll">
        <div className="pad"><h3>Your requests</h3></div>
        {(reqs.data ?? []).length === 0 ? <div className="empty">You have not made any requests.</div> : (
          <table><thead><tr><th>Reference</th><th>Request</th><th>Sent</th><th>Status</th></tr></thead>
            <tbody>{reqs.data!.map((r) => (
              <tr key={r.id}><td><strong>{r.ref}</strong></td><td>{r.subject}{r.resolution && <div className="small">Answer: {r.resolution}</div>}</td><td className="num">{day(r.created_at)}</td>
                <td><span className={"pill " + (r.status === "resolved" ? "good" : r.status === "declined" ? "grey" : "warn")}>{r.status === "open" ? "Open" : r.status === "resolved" ? "Resolved" : "Declined"}</span>{r.status === "open" && <div className="small">Answer due {day(r.due_at)}</div>}</td></tr>))}</tbody></table>
        )}
      </div>
    </section>
  );
}
