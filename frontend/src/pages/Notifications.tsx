import { useNavigate } from "react-router-dom";
import { api, when } from "../api";
import { Status, useLoad } from "../ctx";

type N = { id: string; kind: string; title: string; body: string; link: string; created_at: string; read: boolean };

export default function Notifications({ onChange }: { onChange: () => void }) {
  const navigate = useNavigate();
  const list = useLoad<{ unread: number; items: N[] }>(() => api("/notifications"), []);
  const open = async (n: N) => {
    if (!n.read) await api(`/notifications/${n.id}/read`, { method: "POST" }).catch(() => {});
    onChange();
    if (n.link) navigate(n.link); else list.reload();
  };
  const readAll = async () => { await api("/notifications/read", { method: "POST" }); onChange(); list.reload(); };
  return (
    <>
      <div className="row between">
        <div><h1>Notifications</h1><div className="sub">Things that concern you: access, requests, duplicates to review and columns to match.</div></div>
        {(list.data?.unread ?? 0) > 0 && <button className="btn" onClick={readAll}>Mark all as read</button>}
      </div>
      <Status error={list.error} loading={list.loading && !list.data} />
      {list.data && (
        <div className="card">
          {list.data.items.length === 0 ? <div className="empty">Nothing yet.</div> : (
            <ul className="note">
              {list.data.items.map((n) => (
                <li key={n.id} className={n.read ? "" : "un"}>
                  <span className="dot" aria-hidden="true" />
                  <div style={{ flex: "1 1 300px", minWidth: 0 }}>
                    <button className="linkish" style={{ fontWeight: n.read ? 500 : 700 }} onClick={() => open(n)}>{n.title}</button>
                    {!n.read && <span className="small"> · new</span>}
                    {n.body && <div className="small">{n.body}</div>}
                  </div>
                  <span className="small num">{when(n.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </>
  );
}
