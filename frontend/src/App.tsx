import { useCallback, useEffect, useRef, useState } from "react";
import { onGuardMessage } from "./guard";
import { Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { api, Me, setFormat } from "./api";
import { applyTheme } from "./theme";
import { AppCtx, Ctx } from "./ctx";
import { Avatar, Dialog, DialogRequest, Icon, useTableLabels } from "./ui";
import Login from "./pages/Login";
import Verify from "./pages/Verify";
import Projects from "./pages/Projects";
import Files from "./pages/Files";
import MasterSheets from "./pages/MasterSheets";
import FileDetail from "./pages/FileDetail";
import Trash from "./pages/Trash";
import Access from "./pages/Access";
import Users from "./pages/Users";
import Audit from "./pages/Audit";
import Dashboard from "./pages/Dashboard";
import Downloads from "./pages/Downloads";
import Duplicates from "./pages/Duplicates";
import Records from "./pages/Records";
import Notifications from "./pages/Notifications";
import Registers from "./pages/Registers";
import Contacts from "./pages/Contacts";
import Settings from "./pages/Settings";
import Notice from "./pages/Notice";
import Assistant from "./Assistant";

const ROLE = { admin: "Administrator", manager: "Manager", user: "Employee" };

/** Shown while a page's request is being tried again, e.g. when the free test server is waking up. */
function WakingNotice() {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const h = (e: Event) => setOn(!!(e as CustomEvent).detail);
    window.addEventListener("dh-waking", h);
    return () => window.removeEventListener("dh-waking", h);
  }, []);
  if (!on) return null;
  return <div className="banner" role="status" style={{ position: "fixed", top: 10, left: "50%", transform: "translateX(-50%)", zIndex: 60, boxShadow: "0 4px 16px rgba(0,0,0,.18)" }}>
    The server is waking up or busy. Trying again automatically…</div>;
}

export default function App() {
  const [down, setDown] = useState(false); // the server could not be reached at all
  const [me, setMe] = useState<Me | null | undefined>(undefined); // undefined = still checking
  const [config, setConfig] = useState({ test_mode: false, max_upload_mb: 500, temporary_storage: false, assistant: false, email: false });
  const [toastMsg, setToastMsg] = useState("");
  const [pending, setPending] = useState(0);
  const [dupes, setDupes] = useState(0);
  const [unread, setUnread] = useState(0);
  const [dialog, setDialog] = useState<DialogRequest | null>(null);
  const [navOpen, setNavOpen] = useState(false);       // the side menu on small screens
  const [menuOpen, setMenuOpen] = useState(false);     // the account menu
  const account = useRef<HTMLDivElement>(null);
  const location = useLocation();
  useTableLabels();

  const refreshMe = useCallback(() => {
    api<Me>("/auth/me").then((m) => { setDown(false); setMe(m); })
      .catch((e) => { if (e?.status === 0 || e?.status >= 500) setDown(true); else setMe(null); }); // not signed in is not the same as not reachable
  }, []);
  useEffect(() => {
    refreshMe();
    api("/config").then(setConfig).catch(() => {});
    const out = () => setMe(null);
    window.addEventListener("dh-logout", out);
    return () => window.removeEventListener("dh-logout", out);
  }, [refreshMe]);

  // Appearance and formats come from the saved settings of whoever is signed in.
  const theme = me?.prefs.theme;
  useEffect(() => { if (theme) applyTheme(theme); }, [theme]);
  if (me) setFormat(me.prefs);

  const canManage = !!me && (me.system_role !== "user" || me.is_project_manager);
  useEffect(() => {
    if (!canManage) return;
    api("/access-requests").then((d) => setPending(d.to_decide.length)).catch(() => {});
  }, [canManage, location.pathname]);

  const [dlWaiting, setDlWaiting] = useState(0);
  const signedIn = !!me;
  useEffect(() => {
    if (!signedIn) return;
    const load = () => api("/download-requests/count").then((d) => setDlWaiting(d.waiting)).catch(() => {});
    load();
    window.addEventListener("dh-downloads", load);
    return () => window.removeEventListener("dh-downloads", load);
  }, [signedIn, location.pathname]);
  useEffect(() => {
    if (!signedIn) return;
    api("/duplicates").then((d) => setDupes(d.length)).catch(() => {});
  }, [signedIn, location.pathname]);

  const refreshUnread = useCallback(() => {
    api("/notifications/count").then((d) => setUnread(d.unread)).catch(() => {});
  }, []);
  useEffect(() => {
    if (!signedIn) return;
    refreshUnread();
    const t = window.setInterval(refreshUnread, 60000);
    return () => window.clearInterval(t);
  }, [signedIn, location.pathname, refreshUnread]);

  const toast = useCallback((m: string, ms = 4000) => {
    setToastMsg(m);
    window.setTimeout(() => setToastMsg((cur) => (cur === m ? "" : cur)), ms);
  }, []);

  // Tells the uploader when a file they sent has finished processing, wherever they are on the site.
  const watching = useRef(new Map<string, string>());
  const keepWatching = useRef(0);
  useEffect(() => { onGuardMessage(toast); }, [toast]);
  const checkProcessing = useCallback(async () => {
    try {
      const now: { id: string; name: string }[] = await api("/files/processing");
      const ids = new Set(now.map((x) => x.id));
      now.forEach((x) => watching.current.set(x.id, x.name));
      for (const [id, name] of [...watching.current]) {
        if (ids.has(id)) continue;
        watching.current.delete(id);
        try {
          const d = await api(`/files/${id}`);
          toast(d.status === "ready" ? `“${name}” is ready` : d.status === "rejected" ? `“${name}” was rejected. ${d.status_note}` : `“${name}” finished processing`, 8000);
        } catch { /* deleted in the meantime */ }
        refreshUnread();
        window.dispatchEvent(new Event("dh-files-changed"));
      }
    } catch { /* offline: try again on the next tick */ }
  }, [toast, refreshUnread]);
  useEffect(() => {
    if (!signedIn) return;
    checkProcessing();
    const kick = (e: Event) => {
      const d = (e as CustomEvent).detail;
      if (d?.id) watching.current.set(d.id, d.name);  // known from the start, so even a very quick file is announced
      keepWatching.current = Date.now() + 120000;
      checkProcessing();
    };
    window.addEventListener("dh-upload", kick);
    const t = window.setInterval(() => { if (watching.current.size > 0 || Date.now() < keepWatching.current) checkProcessing(); }, 3000);
    return () => { window.removeEventListener("dh-upload", kick); window.clearInterval(t); };
  }, [signedIn, checkProcessing]);

  const confirm = useCallback<Ctx["confirm"]>((message, opts) => new Promise((resolve) => {
    setDialog({ kind: "confirm", message, title: opts?.title ?? "Are you sure?", action: opts?.action ?? "Confirm", danger: !!opts?.danger,
      done: (ok) => { setDialog(null); resolve(ok); } });
  }), []);
  const ask = useCallback<Ctx["ask"]>((title, initial, opts) => new Promise((resolve) => {
    setDialog({ kind: "ask", title, label: opts?.label ?? "Name", initial: initial ?? "", action: opts?.action ?? "Save", share: opts?.share,
      done: (value) => { setDialog(null); resolve(value); } });
  }), []);

  // Moving to another page closes the menus; so does Escape or a click elsewhere.
  useEffect(() => { setNavOpen(false); setMenuOpen(false); }, [location.pathname]);
  useEffect(() => {
    if (!navOpen && !menuOpen) return;
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { setNavOpen(false); setMenuOpen(false); } };
    const click = (e: MouseEvent) => { if (menuOpen && !account.current?.contains(e.target as Node)) setMenuOpen(false); };
    window.addEventListener("keydown", key);
    window.addEventListener("mousedown", click);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("mousedown", click); };
  }, [navOpen, menuOpen]);

  if (location.pathname === "/verify") return <Verify />;
  if (down) return <div className="center stack" style={{ gap: 12, textAlign: "center" }}><WakingNotice /><div>The server could not be reached. On the free test setup it may still be waking up.</div>
    <div><button className="btn pri" onClick={() => { setDown(false); refreshMe(); }}>Try again</button></div></div>;
  if (me === undefined) return <div className="center" role="status"><WakingNotice />Loading…</div>;
  if (me === null) return <><WakingNotice /><Login onDone={refreshMe} /></>;
  if (me.notice_needed) return <AppCtx.Provider value={{ me, config, toast, refreshMe, confirm, ask }}><Notice gate onDone={refreshMe} onLogout={() => api("/auth/logout", { method: "POST" }).finally(() => setMe(null))} /></AppCtx.Provider>;

  const logout = () => api("/auth/logout", { method: "POST" }).finally(() => setMe(null));
  const nav = ({ isActive }: { isActive: boolean }) => "nav" + (isActive ? " on" : "");

  const roleLabel = me.system_role === "user" && me.is_project_manager ? "Project manager" : ROLE[me.system_role];
  const item = (to: string, icon: string, label: string, n = 0, alert = false) => (
    <NavLink to={to} end={to === "/"} className={nav}><Icon name={icon} />{label}{n > 0 && <span className={"count" + (alert ? " alert" : "")}>{n}</span>}</NavLink>
  );

  return (
    <AppCtx.Provider value={{ me, config, toast, refreshMe, confirm, ask }}>
      <WakingNotice />
      <div className="app">
        <header className="topbar">
          <button className="iconbtn" aria-label="Open the menu" aria-expanded={navOpen} onClick={() => setNavOpen(true)}><Icon name="menu" size={20} /></button>
          <Link to="/" className="brand"><img src="/logo.png" alt="" />DataHub</Link>
          <span className="spacer" />
          <Link to="/notifications" className="iconbtn" aria-label={unread > 0 ? `Notifications, ${unread} unread` : "Notifications"}><Icon name="bell" size={20} />{unread > 0 && <span className="badge" />}</Link>
        </header>
        {navOpen && <button className="scrim" aria-label="Close the menu" onClick={() => setNavOpen(false)} />}
        <nav className={"side" + (navOpen ? " open" : "")} aria-label="Main">
          <Link to="/" className="brand"><img src="/logo.png" alt="" />DataHub</Link>
          {config.test_mode && <div className="envtag">Test setup · sample data only</div>}
          {item("/", "projects", "Projects")}
          {item("/files", "files", "All files")}
          {item("/master-sheets", "master", "Master sheets")}
          {item("/contacts", "contacts", "Common contacts")}
          {item("/notifications", "bell", "Notifications", unread, true)}
          {item("/downloads", "files", "Downloads", dlWaiting)}
          {(canManage || dupes > 0) && item("/duplicates", "duplicates", "Duplicates", dupes)}
          {item("/trash", "trash", "Trash")}
          {canManage && <div className="sec">MANAGE</div>}
          {canManage && item("/dashboard", "dash", "Dashboard")}
          {canManage && item("/access", "access", "Access", pending)}
          {canManage && item("/audit", "audit", "Audit log")}
          {me.system_role === "admin" && <div className="sec">ADMIN</div>}
          {me.system_role === "admin" && item("/users", "users", "Users and groups")}
          {me.system_role === "admin" && item("/registers", "sheet", "Sheets registers")}
          <div className="account" ref={account}>
            {menuOpen && (
              <div className="menu">
                <div className="who"><div>{me.name}</div><div>{me.email}</div></div>
                <Link to="/settings" className="menuitem"><Icon name="settings" size={16} />Settings</Link>
                <button onClick={logout}><Icon name="logout" size={16} />Log out</button>
              </div>
            )}
            <button className="account-btn" aria-haspopup="true" aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}>
              <Avatar name={me.name} version={me.avatar} />
              <span style={{ minWidth: 0 }}><span className="name" style={{ display: "block" }}>{me.name}</span><span className="role" style={{ display: "block" }}>{roleLabel}</span></span>
              <Icon name="chevron" size={16} />
            </button>
          </div>
        </nav>
        <main>
          <div className="page">
          {config.temporary_storage && (
            <div className="banner">Files are in temporary storage on this test setup and are cleared whenever the service restarts. Upload sample files only.</div>
          )}
          <Routes>
            <Route path="/" element={<Projects />} />
            <Route path="/files" element={<Files />} />
            <Route path="/master-sheets" element={<MasterSheets />} />
            <Route path="/projects/:projectId" element={<Files />} />
            <Route path="/projects/:projectId/search" element={<Records />} />
            <Route path="/files/:fileId" element={<FileDetail />} />
            <Route path="/settings/*" element={<Settings />} />
            <Route path="/contacts" element={<Contacts />} />
            <Route path="/trash" element={<Trash />} />
            <Route path="/duplicates" element={<Duplicates />} />
            <Route path="/notifications" element={<Notifications onChange={refreshUnread} />} />
            <Route path="/registers" element={me.system_role === "admin" ? <Registers /> : <Navigate to="/" />} />
            <Route path="/access" element={canManage ? <Access /> : <Navigate to="/" />} />
            <Route path="/downloads" element={<Downloads />} />
            <Route path="/dashboard" element={canManage ? <Dashboard /> : <Navigate to="/" />} />
            <Route path="/audit" element={canManage ? <Audit /> : <Navigate to="/" />} />
            <Route path="/users" element={me.system_role === "admin" ? <Users /> : <Navigate to="/" />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
          </div>
        </main>
      </div>
      {config.assistant && <Assistant />}
      {toastMsg && <div className="toast" role="status">{toastMsg}</div>}
      {dialog && <Dialog key={dialog.title + ("message" in dialog ? dialog.message : "")} req={dialog} />}
    </AppCtx.Provider>
  );
}
