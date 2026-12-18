import { useCallback, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { api, Me } from "./api";
import { AppCtx } from "./ctx";
import Login from "./pages/Login";
import Verify from "./pages/Verify";
import Projects from "./pages/Projects";
import Files from "./pages/Files";
import FileDetail from "./pages/FileDetail";
import Trash from "./pages/Trash";
import Access from "./pages/Access";
import Users from "./pages/Users";
import Audit from "./pages/Audit";
import Duplicates from "./pages/Duplicates";
import Model from "./pages/Model";
import Notifications from "./pages/Notifications";
import Registers from "./pages/Registers";
import Contacts from "./pages/Contacts";

const ROLE = { admin: "Administrator", manager: "Manager", user: "Employee" };

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined); // undefined = still checking
  const [config, setConfig] = useState({ test_mode: false, max_upload_mb: 500, temporary_storage: false });
  const [toastMsg, setToastMsg] = useState("");
  const [pending, setPending] = useState(0);
  const [dupes, setDupes] = useState(0);
  const [unread, setUnread] = useState(0);
  const location = useLocation();

  const refreshMe = useCallback(() => {
    api<Me>("/auth/me").then(setMe).catch(() => setMe(null));
  }, []);
  useEffect(() => {
    refreshMe();
    api("/config").then(setConfig).catch(() => {});
    const out = () => setMe(null);
    window.addEventListener("dh-logout", out);
    return () => window.removeEventListener("dh-logout", out);
  }, [refreshMe]);

  const canManage = !!me && (me.system_role !== "user" || me.is_project_manager);
  useEffect(() => {
    if (!canManage) return;
    api("/access-requests").then((d) => setPending(d.to_decide.length)).catch(() => {});
  }, [canManage, location.pathname]);

  const signedIn = !!me;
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

  const toast = useCallback((m: string) => {
    setToastMsg(m);
    window.setTimeout(() => setToastMsg((cur) => (cur === m ? "" : cur)), 4000);
  }, []);

  if (location.pathname === "/verify") return <Verify />;
  if (me === undefined) return <div className="center">Loading…</div>;
  if (me === null) return <Login onDone={refreshMe} />;

  const logout = () => api("/auth/logout", { method: "POST" }).finally(() => setMe(null));
  const nav = ({ isActive }: { isActive: boolean }) => "nav" + (isActive ? " on" : "");

  return (
    <AppCtx.Provider value={{ me, config, toast, refreshMe }}>
      <div className="app">
        <nav className="side" aria-label="Main">
          <div className="brand">DataHub</div>
          {config.test_mode && <div className="sample">Test setup · sample data only</div>}
          <NavLink to="/" end className={nav}>Projects</NavLink>
          <NavLink to="/files" className={nav}>All files</NavLink>
          <NavLink to="/contacts" className={nav}>Common contacts</NavLink>
          <NavLink to="/notifications" className={nav}>Notifications{unread > 0 && <span className="count">{unread}</span>}</NavLink>
          {(canManage || dupes > 0) && <NavLink to="/duplicates" className={nav}>Duplicates{dupes > 0 && <span className="count">{dupes}</span>}</NavLink>}
          <NavLink to="/trash" className={nav}>Trash</NavLink>
          {canManage && <div className="sec">MANAGE</div>}
          {canManage && <NavLink to="/access" className={nav}>Access{pending > 0 && <span className="count">{pending}</span>}</NavLink>}
          {canManage && <NavLink to="/audit" className={nav}>Audit log</NavLink>}
          {me.system_role === "admin" && <div className="sec">ADMIN</div>}
          {me.system_role === "admin" && <NavLink to="/users" className={nav}>Users and groups</NavLink>}
          {me.system_role === "admin" && <NavLink to="/registers" className={nav}>Sheets registers</NavLink>}
          <div className="who">
            <div className="name">{me.name}</div>
            <div className="role">{me.system_role === "user" && me.is_project_manager ? "Project manager" : ROLE[me.system_role]}</div>
            <button onClick={logout}>Log out</button>
          </div>
        </nav>
        <main>
          {config.temporary_storage && (
            <div className="banner">Files are in temporary storage on this test setup and are cleared whenever the service restarts. Upload sample files only.</div>
          )}
          <Routes>
            <Route path="/" element={<Projects />} />
            <Route path="/files" element={<Files />} />
            <Route path="/projects/:projectId" element={<Files />} />
            <Route path="/projects/:projectId/model" element={<Model />} />
            <Route path="/files/:fileId" element={<FileDetail />} />
            <Route path="/contacts" element={<Contacts />} />
            <Route path="/trash" element={<Trash />} />
            <Route path="/duplicates" element={<Duplicates />} />
            <Route path="/notifications" element={<Notifications onChange={refreshUnread} />} />
            <Route path="/registers" element={me.system_role === "admin" ? <Registers /> : <Navigate to="/" />} />
            <Route path="/access" element={canManage ? <Access /> : <Navigate to="/" />} />
            <Route path="/audit" element={canManage ? <Audit /> : <Navigate to="/" />} />
            <Route path="/users" element={me.system_role === "admin" ? <Users /> : <Navigate to="/" />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
        </main>
      </div>
      {toastMsg && <div className="toast" role="status">{toastMsg}</div>}
    </AppCtx.Provider>
  );
}
