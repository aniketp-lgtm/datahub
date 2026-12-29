// Shared interface pieces: icons, the dialog, and the frame of the sign-in pages.
import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";

const PATHS: Record<string, ReactNode> = {
  projects: <><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h3.6l1.8 2h5.6A1.5 1.5 0 0 1 17 8.5v6a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 14.5z" /></>,
  files: <><path d="M11.5 3h-5A1.5 1.5 0 0 0 5 4.5v11A1.5 1.5 0 0 0 6.5 17h7a1.5 1.5 0 0 0 1.5-1.5v-9z" /><path d="M11.5 3v3.5H15M8 10.5h4M8 13.5h4" /></>,
  contacts: <><circle cx="8" cy="7.5" r="2.5" /><path d="M3 16c.4-2.6 2.3-4 5-4s4.6 1.4 5 4M13 5.2a2.5 2.5 0 0 1 0 4.6M14.5 12.3c1.4.5 2.3 1.8 2.5 3.7" /></>,
  bell: <><path d="M5.5 8.5a4.5 4.5 0 0 1 9 0c0 3.5 1.5 4.5 1.5 4.5H4s1.5-1 1.5-4.5zM8.5 15.5a1.6 1.6 0 0 0 3 0" /></>,
  duplicates: <><rect x="7" y="7" width="9.5" height="9.5" rx="1.5" /><path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v6.5A1.5 1.5 0 0 0 5 13h2" /></>,
  trash: <><path d="M4 6h12M8 6V4.5h4V6M5.5 6l.7 9.1a1.5 1.5 0 0 0 1.5 1.4h4.6a1.5 1.5 0 0 0 1.5-1.4L14.5 6M8.5 9v4.5M11.5 9v4.5" /></>,
  access: <><circle cx="7" cy="12.5" r="3.2" /><path d="M9.3 10.2 16 3.5M13 6.5l2 2M15 4.5l1.5 1.5" /></>,
  audit: <><path d="M6.5 5.5H16M6.5 10H16M6.5 14.5H16" /><circle cx="3.8" cy="5.5" r=".6" /><circle cx="3.8" cy="10" r=".6" /><circle cx="3.8" cy="14.5" r=".6" /></>,
  users: <><circle cx="10" cy="7" r="3" /><path d="M4 16.5c.5-3 2.8-4.7 6-4.7s5.5 1.7 6 4.7" /></>,
  master: <><path d="M10 3 3 6.5 10 10l7-3.5z" /><path d="M3 10.5 10 14l7-3.5M3 14l7 3.5 7-3.5" /></>,
  sheet: <><rect x="3.5" y="4" width="13" height="12" rx="1.5" /><path d="M3.5 8h13M3.5 12h13M8.5 8v8" /></>,
  search: <><circle cx="8.5" cy="8.5" r="4.5" /><path d="m12 12 4.5 4.5" /></>,
  menu: <><path d="M3.5 6h13M3.5 10h13M3.5 14h13" /></>,
  chevron: <><path d="m6 12 4-4 4 4" /></>,
  settings: <><circle cx="10" cy="10" r="2.5" /><path d="M10 3v1.8M10 15.2V17M3 10h1.8M15.2 10H17M5.05 5.05l1.27 1.27M13.68 13.68l1.27 1.27M14.95 5.05l-1.27 1.27M6.32 13.68l-1.27 1.27" /></>,
  dash: <><path d="M4 16V9M8.5 16V4M13 16v-5M17 16V7" /></>,
  check: <><path d="m4.5 10.5 3.5 3.5 7.5-8" /></>,
  cross: <><path d="m6 6 8 8M14 6l-8 8" /></>,
  eye: <><path d="M2.5 10S5 5 10 5s7.5 5 7.5 5-2.5 5-7.5 5-7.5-5-7.5-5z" /><circle cx="10" cy="10" r="2" /></>,
  eyeoff: <><path d="M2.5 10S5 5 10 5c1.2 0 2.3.3 3.2.8M17.5 10S15 15 10 15c-1.2 0-2.3-.3-3.2-.8M3.5 3.5l13 13" /></>,
  logout: <><path d="M8 4H5.5A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8M12.5 13l3-3-3-3M15.5 10H8" /></>,
};

export function Icon({ name, size = 18 }: { name: keyof typeof PATHS | string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {PATHS[name]}
    </svg>
  );
}

/** Copies each column heading onto the cells below it (data-label), so that on a phone, where a
    table is shown as a list of cards, every value can still be shown next to its heading. */
export function useTableLabels() {
  useEffect(() => {
    const label = () => {
      document.querySelectorAll<HTMLTableElement>("main table:not(.grid-table):not(.diff)").forEach((table) => {
        const heads = Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent?.trim() ?? "");
        table.querySelectorAll("tbody tr").forEach((tr) => {
          Array.from(tr.children).forEach((cell, i) => {
            const text = heads[i] ?? "";
            if (cell.getAttribute("data-label") !== text) cell.setAttribute("data-label", text);
          });
        });
      });
    };
    label();
    const seen = new MutationObserver(label);
    seen.observe(document.body, { childList: true, subtree: true });
    return () => seen.disconnect();
  }, []);
}

/** The button that shows or hides a page's filters on a phone. Hidden on larger screens,
    where the filters are always visible. */
export function FilterToggle({ open, active, onToggle, label = "Filters and sorting" }: { open: boolean; active: boolean; onToggle: () => void; label?: string }) {
  return (
    <button type="button" className="btn only-phone" aria-expanded={open} onClick={onToggle}>
      {open ? "Hide filters" : label}{active && !open && <span className="pill">On</span>}
    </button>
  );
}

export type DialogRequest =
  | { kind: "confirm"; title: string; message: string; action: string; danger: boolean; done: (ok: boolean) => void }
  | { kind: "ask"; title: string; label: string; initial: string; action: string; share?: { email: string; role: string }; done: (value: string | null) => void };

/** The address a Google Sheet must be shared with before DataHub can use it, with one click to copy it. */
export function ShareStep({ email, role = "Editor", onDone, title }: { email: string; role?: string; onDone?: (done: boolean) => void; title?: string }) {
  const [copied, setCopied] = useState(false);
  const code = useRef<HTMLElement>(null);
  async function copy() {
    try { await navigator.clipboard.writeText(email); }
    catch {  // older browsers, or no permission: select the text so Ctrl+C works
      const r = document.createRange(); r.selectNodeContents(code.current!); const sel = window.getSelection(); sel?.removeAllRanges(); sel?.addRange(r);
      document.execCommand?.("copy");
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2500);
  }
  return (
    <div className="share-step" role="group" aria-label="Share the sheet first">
      <div className="share-head">{!title && <span className="share-n">1</span>}{title ?? "Share your Google Sheet with this address first"}</div>
      <div className="share-row">
        <code ref={code} className="share-mail">{email}</code>
        <button type="button" className="btn pri sm" onClick={copy}>{copied ? "Copied ✓" : "Copy address"}</button>
      </div>
      <div className="small">In Google Sheets press <strong>Share</strong>, paste this address, choose <strong>{role}</strong>, then <strong>Send</strong>. Linking does not work until this is done.</div>
      {onDone && <label className="share-ok"><input type="checkbox" onChange={(e) => onDone(e.target.checked)} /> I have shared the sheet with this address</label>}
    </div>
  );
}

/** A modal for a yes/no question or one line of text. Escape and Cancel both answer "no". */
export function Dialog({ req }: { req: DialogRequest }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [value, setValue] = useState(req.kind === "ask" ? req.initial : "");
  const answered = useRef(false);
  const [shared, setShared] = useState(false); // dialogs that need a sheet shared first: ticked once it has been
  useEffect(() => {
    const el = ref.current!;
    if (!el.open) el.showModal();
    if (req.kind === "ask") el.querySelector<HTMLInputElement>("input[type=text]")?.select();
  }, [req]);
  const finish = (ok: boolean) => {
    if (answered.current) return;
    answered.current = true;
    if (req.kind === "confirm") req.done(ok);
    else req.done(ok ? value : null);
  };
  const submit = (e: FormEvent) => { e.preventDefault(); finish(true); };
  return (
    <dialog ref={ref} className="dlg" aria-labelledby="dlg-title" onClose={() => finish(false)} onClick={(e) => e.target === ref.current && finish(false)}>
      <form onSubmit={submit}>
        <h2 id="dlg-title">{req.title}</h2>
        {req.kind === "confirm"
          ? req.message && <div className="body">{req.message}</div>
          : <>
            {req.share && <ShareStep email={req.share.email} role={req.share.role} onDone={setShared} />}
            <label className="field"><span>{req.share && <span className="share-n2">2</span>}{req.label}</span><input type="text" autoFocus={!req.share} maxLength={500} value={value} onChange={(e) => setValue(e.target.value)} /></label>
          </>}
        <div className="actions">
          <button type="button" className="btn" onClick={() => finish(false)}>Cancel</button>
          <button className={"btn " + (req.kind === "confirm" && req.danger ? "danger solid" : "pri")} autoFocus={req.kind === "confirm"} disabled={req.kind === "ask" && (!value.trim() || (!!req.share && !shared))}>{req.action}</button>
        </div>
      </form>
    </dialog>
  );
}

/** Frame shared by the log-in and set-password pages. */
export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="auth">
      <div className="auth-brand">
        <div className="mark"><img src="/logo.png" alt="" />DataHub</div>
        <div>
          <h2>Project files, kept in order.</h2>
          <ul>
            <li>Each person sees only the projects they have been given access to.</li>
            <li>Search inside spreadsheets, documents, slides and PDFs.</li>
            <li>Every upload, download and change of access is recorded.</li>
          </ul>
        </div>
        <div className="foot">Accounts are created by an administrator.</div>
      </div>
      <div className="auth-form">{children}</div>
    </div>
  );
}

/** A person's picture, or their initials when they have none. `version` changes when the picture does. */
export function Avatar({ name, version, size = 32, src }: { name: string; version?: number | null; size?: number; src?: string }) {
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "?";
  const url = src ?? (version ? `/api/settings/avatar?v=${version}` : "");
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [url]);
  return (
    <span className="avatar" style={{ width: size, height: size, fontSize: Math.max(11, Math.round(size * 0.37)) }} aria-hidden="true">
      {url && !broken ? <img src={url} alt="" onError={() => setBroken(true)} /> : initials}
    </span>
  );
}
