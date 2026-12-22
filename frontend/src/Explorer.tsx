// The file explorer for one project: folder tree, breadcrumb, toolbar, list and grid views, selection,
// context menu, rename in place, move/copy/delete, drag and drop, keyboard shortcuts and a details panel.
// Every action goes to the server, which checks permissions again for every item.
import { MouseEvent as RMouseEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, BulkResult, day, FileRow, Folder, ItemRef, Project, size } from "./api";
import { TypeTag, useApp } from "./ctx";
import RequestDownload, { Ask } from "./RequestDownload";
import { Icon } from "./ui";

type Entry = { key: string; kind: "file" | "folder"; id: string; name: string; file?: FileRow; folder?: Folder };
type Props = {
  project: Project | null; folders: Folder[]; files: FileRow[]; total: number; folderId: string | null; searching: boolean;
  sort: string; order: string; onSort: (sort: string, order: string) => void;
  go: (id: string | null) => void; reload: () => void; loading: boolean;
  allIds: () => Promise<string[]>; download: (f: FileRow) => void; newFolderRef: React.MutableRefObject<(() => void) | null>;
};

// What was copied or cut stays in memory while the person moves between folders and projects.
let clipboard: { mode: "copy" | "cut"; projectId: string; items: ItemRef[]; names: string[] } | null = null;

const keyOf = (kind: string, id: string) => (kind === "folder" ? "d:" : "f:") + id;
const ref = (e: Entry): ItemRef => ({ kind: e.kind, id: e.id });
const names = (list: Entry[]) => list.slice(0, 6).map((e) => `“${e.name}”`).join(", ") + (list.length > 6 ? ` and ${list.length - 6} more` : "");
const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const SHORTCUTS: [string, string][] = [["↑ / ↓", "Move the selection (← / → in grid view)"], ["Shift+↑ / ↓", "Extend the selection"], ["Ctrl+↑ / ↓, then Space", "Move without selecting, then add or remove an item"], ["Home / End / PageUp / PageDown", "Jump (add Shift to select the range)"], ["Type letters", "Jump to the item that starts with them"], ["Ctrl+A", "Select all shown"], ["Ctrl+I", "Invert selection"], ["Ctrl+Shift+N", "New folder"], ["Alt+Enter", "Properties"], ["F5", "Refresh"], ["Esc", "Clear selection / close"], ["F2", "Rename"], ["Delete", "Move to the trash"], ["Ctrl+C / Ctrl+X / Ctrl+V", "Copy, cut, paste"], ["Enter", "Open"], ["Backspace", "Up one folder"], ["Ctrl+F", "Search"], ["Shift+click / Ctrl+click", "Select a range / add to selection"], ["?", "This list"]];

export default function Explorer(p: Props) {
  const { toast, confirm, ask, me } = useApp();
  const isAdmin = me.system_role === "admin";
  const [req, setReq] = useState<Ask | null>(null);
  const nav = useNavigate();
  const { project, folders, files, folderId } = p;
  const flat = !project; // "All files": files from every project, no folders
  const manageFolders = !!project && project.my_level >= 2;
  const canAdd = !!project && project.can_upload && !project.archived;
  const [view, setView] = useState<"list" | "grid">(() => (localStorage.getItem("dh-view") === "grid" ? "grid" : "list"));
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [anchor, setAnchor] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string | null>(null); // the item the keyboard is on
  const typed = useRef({ text: "", at: 0 });
  const [menu, setMenu] = useState<{ x: number; y: number; target: string | null } | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [picker, setPicker] = useState<"move" | "copy" | null>(null);
  const [details, setDetails] = useState(false);
  const [help, setHelp] = useState(false);
  const [report, setReport] = useState<{ title: string; lines: string[] } | null>(null);
  const [dropOn, setDropOn] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [, tick] = useState(0);
  const busy = useRef(false);
  const box = useRef<HTMLDivElement>(null);

  const children = useMemo(() => (p.searching ? [] : folders.filter((f) => f.parent_id === folderId)), [folders, folderId, p.searching]);
  const entries: Entry[] = useMemo(() => {
    const dir = p.sort === "name" && p.order === "desc" ? -1 : 1;
    const ds = [...children].sort((a, b) => dir * a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true }))
      .map((f): Entry => ({ key: keyOf("folder", f.id), kind: "folder", id: f.id, name: f.name, folder: f }));
    return [...ds, ...files.map((f): Entry => ({ key: keyOf("file", f.id), kind: "file", id: f.id, name: f.name, file: f }))];
  }, [children, files, p.sort, p.order]);
  const byKey = useMemo(() => new Map(entries.map((e) => [e.key, e])), [entries]);
  const chosen = entries.filter((e) => sel.has(e.key));
  const one = chosen.length === 1 ? chosen[0] : null;

  // The selection never reaches past what is on screen: it clears when the folder, the filters or the data change.
  useEffect(() => { setSel(new Set()); setAnchor(null); setCursor(null); setRenaming(null); setMenu(null); }, [folderId, p.searching, project?.id]);
  useEffect(() => setSel((s) => { const keep = new Set([...s].filter((k) => byKey.has(k))); return keep.size === s.size ? s : keep; }), [byKey]);

  const can = {
    rename: (e: Entry) => (e.kind === "file" ? !!e.file?.can_edit : manageFolders),
    remove: (e: Entry) => (e.kind === "file" ? !!e.file?.can_edit : manageFolders),
    move: (e: Entry) => !flat && (e.kind === "file" ? !!e.file?.can_edit : manageFolders),
    copy: (e: Entry) => e.kind === "file" && e.file?.status === "ready" && !e.file.linked,
  };
  // Download: administrators download freely; everyone else needs an approved request.
  const dlOk = (e: Entry) => e.kind === "file" && e.file?.status === "ready" && (e.file.download === "free" || e.file.download === "granted");
  const needsRequest = (e: Entry) => e.kind === "folder" || (e.file?.status === "ready" && e.file.download === "none");
  const projectOf = (e: Entry) => (e.kind === "file" ? e.file!.project.id : project?.id);
  const canAsk = !isAdmin && chosen.length > 0 && chosen.some(needsRequest) && new Set(chosen.map(projectOf)).size === 1;
  const askDownload = (whole = false) => {
    if (whole && project) { setReq({ projectId: project.id, fileIds: [], folderIds: [], whole: true, summary: `Every file in “${project.name}”` }); return; }
    const list = chosen.filter(needsRequest);
    if (!list.length) return;
    const files = list.filter((e) => e.kind === "file"), dirs = list.filter((e) => e.kind === "folder");
    setReq({ projectId: projectOf(list[0])!, fileIds: files.map((e) => e.id), folderIds: dirs.map((e) => e.id), whole: false,
      summary: [files.length && plural(files.length, "file"), dirs.length && `everything in ${plural(dirs.length, "folder")}`].filter(Boolean).join(" and ") });
  };
  const allow = (fn: (e: Entry) => boolean) => chosen.length > 0 && chosen.every(fn);

  const select = (e: Entry, ev: { ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }) => {
    setCursor(e.key);
    if (ev.shiftKey && anchor) {
      const a = entries.findIndex((x) => x.key === anchor), b = entries.findIndex((x) => x.key === e.key);
      if (a >= 0 && b >= 0) { setSel(new Set(entries.slice(Math.min(a, b), Math.max(a, b) + 1).map((x) => x.key))); return; }
    }
    if (ev.ctrlKey || ev.metaKey) {
      setSel((s) => { const n = new Set(s); n.has(e.key) ? n.delete(e.key) : n.add(e.key); return n; });
    } else setSel(new Set([e.key]));
    setAnchor(e.key);
  };

  const open = (e: Entry) => (e.kind === "folder" ? p.go(e.id) : nav(`/files/${e.id}`));
  const finish = (r: BulkResult, verb: string, verbed: string) => {
    if (r.failed === 0) toast(`${plural(r.done, "item")} ${verbed}`);
    else {
      toast(r.done ? `${r.done} of ${r.results.length} items ${verbed}. ${r.failed} could not be ${verbed}.` : `Nothing was ${verbed}.`);
      setReport({ title: `${verb}: ${r.done} done, ${r.failed} not done`, lines: r.results.filter((x) => !x.ok).map((x) => `${x.name || "Item"}: ${x.error}`) });
    }
    setSel(new Set());
    p.reload();
  };
  const run = async (fn: () => Promise<void>) => {
    if (busy.current) return; // one action at a time: no double submits
    busy.current = true; setWorking(true);
    try { await fn(); } catch (err: any) { toast(err.message); }
    busy.current = false; setWorking(false);
  };

  const newFolder = useCallback(() => run(async () => {
    if (!canAdd || !project) return;
    const name = await ask("New folder", "", { label: "Folder name", action: "Create folder" });
    if (!name?.trim()) return;
    await api(`/projects/${project.id}/folders`, { method: "POST", json: { name, parent_id: folderId } });
    toast("Folder created"); p.reload();
  }), [canAdd, project?.id, folderId]);
  p.newFolderRef.current = newFolder;

  const startRename = (e: Entry | null = one) => {
    if (!e || !can.rename(e)) return;
    const dot = e.kind === "file" ? e.name.lastIndexOf(".") : -1;
    setDraft(dot > 0 ? e.name.slice(0, dot) : e.name); // the extension is kept out of the editor and stays as it is
    setRenaming(e.key); setMenu(null);
  };
  const commitRename = async (e: Entry) => {
    const text = draft.trim();
    setRenaming(null);
    const ext = e.kind === "file" && e.name.lastIndexOf(".") > 0 ? e.name.slice(e.name.lastIndexOf(".")) : "";
    if (!text || text + ext === e.name) return;
    await run(async () => {
      await api("/items/rename", { method: "POST", json: { kind: e.kind, id: e.id, name: text + ext } });
      toast("Renamed"); p.reload();
    });
  };

  const remove = (list: Entry[] = chosen) => run(async () => {
    if (!list.length || !list.every(can.remove)) { toast("You do not have permission to delete this"); return; }
    const inside = list.filter((e) => e.kind === "folder").reduce((n, e) => n + (e.folder?.file_count ?? 0), 0);
    const msg = `${names(list)} will be moved to the trash${inside ? `, with the ${plural(inside, "file")} inside` : ""}. You can restore ${list.length === 1 ? "it" : "them"} from the trash for the next 30 days.`;
    if (!(await confirm(msg, { title: `Delete ${plural(list.length, "item")}?`, action: "Move to trash", danger: true }))) return;
    finish(await api("/items/delete", { method: "POST", json: { items: list.map(ref) } }), "Delete", "moved to the trash");
  });

  const send = (kind: "move" | "copy", items: ItemRef[], projectId: string, dest: string | null, onConflict = "skip") => run(async () => {
    const r: BulkResult = await api(`/items/${kind}`, { method: "POST", json: { items, project_id: projectId, folder_id: dest, on_conflict: onConflict } });
    finish(r, kind === "move" ? "Move" : "Copy", kind === "move" ? "moved" : "copied");
  });
  const copyToClip = (mode: "copy" | "cut", list: Entry[] = chosen) => {
    if (!list.length) return;
    if (!list.every(mode === "cut" ? can.move : can.copy)) { toast(mode === "cut" ? "You do not have permission to move this" : "Folders and linked Google Sheets cannot be copied"); return; }
    clipboard = { mode, projectId: project?.id ?? "", items: list.map(ref), names: list.map((e) => e.name) };
    toast(`${plural(list.length, "item")} ${mode === "cut" ? "cut" : "copied"}. Open the destination and press Ctrl+V.`); tick((n) => n + 1);
  };
  const paste = () => {
    if (!clipboard || !canAdd || !project) return;
    const c = clipboard;
    if (c.mode === "cut") clipboard = null;
    send(c.mode === "cut" ? "move" : "copy", c.items, project.id, folderId);
  };
  const download = () => { if (one && dlOk(one)) p.download(one.file!); };
  const selectAllShown = () => setSel(new Set(entries.map((e) => e.key)));
  const selectAllInFolder = () => run(async () => {
    const ids = await p.allIds();
    setSel(new Set([...children.map((f) => keyOf("folder", f.id)), ...ids.map((i) => keyOf("file", i))]));
    toast(`Selected everything in this ${p.searching ? "search" : "folder"} (${plural(ids.length + children.length, "item")})`);
  });
  // Moves the keyboard position like Windows Explorer: plain arrows select one item, Shift extends the range,
  // Ctrl moves without changing the selection (Space then toggles the item), Ctrl+Shift extends and keeps the rest.
  const columns = () => {
    if (view !== "grid" || !box.current) return 1;
    const els = Array.from(box.current.querySelectorAll<HTMLElement>(".xp-row.item"));
    return Math.max(1, els.filter((el) => el.offsetTop === els[0]?.offsetTop).length);
  };
  const moveTo = (i: number, ev: { shiftKey: boolean; ctrlKey: boolean; metaKey: boolean }) => {
    if (!entries.length) return;
    const at = Math.max(0, Math.min(entries.length - 1, i)), e = entries[at];
    const mod = ev.ctrlKey || ev.metaKey;
    setCursor(e.key);
    if (ev.shiftKey) {
      const from = Math.max(0, entries.findIndex((x) => x.key === (anchor ?? cursor ?? e.key)));
      const range = entries.slice(Math.min(from, at), Math.max(from, at) + 1).map((x) => x.key);
      setSel(mod ? new Set([...sel, ...range]) : new Set(range));
      if (!anchor) setAnchor(entries[from].key);
    } else if (!mod) { setSel(new Set([e.key])); setAnchor(e.key); }
    window.requestAnimationFrame(() => box.current?.querySelector(`[data-key="${e.key}"]`)?.scrollIntoView({ block: "nearest" }));
  };
  const navKey = (ev: KeyboardEvent): boolean => {
    const cur = cursor ? entries.findIndex((x) => x.key === cursor) : -1;
    const cols = columns(), page = Math.max(1, Math.floor((box.current?.clientHeight ?? 400) / 46)) * cols;
    let to: number | null = null;
    if (ev.key === "ArrowDown") to = cur < 0 ? 0 : cur + cols;
    else if (ev.key === "ArrowUp") to = cur < 0 ? entries.length - 1 : cur - cols;
    else if (ev.key === "ArrowRight" && view === "grid") to = cur < 0 ? 0 : cur + 1;
    else if (ev.key === "ArrowLeft" && view === "grid") to = cur < 0 ? entries.length - 1 : cur - 1;
    else if (ev.key === "Home") to = 0;
    else if (ev.key === "End") to = entries.length - 1;
    else if (ev.key === "PageDown") to = cur < 0 ? 0 : cur + page;
    else if (ev.key === "PageUp") to = cur < 0 ? entries.length - 1 : cur - page;
    if (to === null) return false;
    ev.preventDefault();
    moveTo(to, ev);
    return true;
  };
  const shown = new Set(entries.map((e) => e.key));
  const hiddenSelected = [...sel].filter((k) => !shown.has(k)).length;

  // Keyboard shortcuts, never while typing or while a dialog is open.
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const t = ev.target as HTMLElement;
      if (t.closest("input, textarea, select, [contenteditable]") || document.querySelector("dialog[open]")) { return; }
      const mod = ev.ctrlKey || ev.metaKey, k = ev.key.toLowerCase();
      if (!ev.altKey && navKey(ev)) return;
      if (ev.altKey && ev.key === "ArrowUp") { const cur = folders.find((f) => f.id === folderId); if (cur) { ev.preventDefault(); p.go(cur.parent_id); } }
      else if (mod && ev.shiftKey && k === "n") { ev.preventDefault(); newFolder(); }
      else if (ev.altKey && ev.key === "Enter") { if (one) { ev.preventDefault(); setDetails(true); } }
      else if (mod && k === "i") { ev.preventDefault(); setSel(new Set(entries.filter((e) => !sel.has(e.key)).map((e) => e.key))); }
      else if (ev.key === " " && cursor && byKey.has(cursor)) { ev.preventDefault(); setSel((s) => { const n = new Set(s); n.has(cursor) ? n.delete(cursor) : n.add(cursor); return n; }); setAnchor(cursor); }
      else if (ev.key === "F5") { ev.preventDefault(); p.reload(); }
      else if (mod && k === "a") { ev.preventDefault(); selectAllShown(); }
      else if (mod && k === "c") { if (sel.size) { ev.preventDefault(); copyToClip("copy"); } }
      else if (mod && k === "x") { if (sel.size) { ev.preventDefault(); copyToClip("cut"); } }
      else if (mod && k === "v") { if (clipboard) { ev.preventDefault(); paste(); } }
      else if (mod && k === "f") { ev.preventDefault(); document.querySelector<HTMLInputElement>('input[aria-label="Search"]')?.focus(); }
      else if (ev.key === "F2") { ev.preventDefault(); startRename(); }
      else if (ev.key === "Delete") { if (sel.size) { ev.preventDefault(); remove(); } }
      else if (ev.key === "Enter") { if (one) { ev.preventDefault(); open(one); } }
      else if (ev.key === "Backspace") { const cur = folders.find((f) => f.id === folderId); if (cur) { ev.preventDefault(); p.go(cur.parent_id); } }
      else if (ev.key.length === 1 && !mod && !ev.altKey && ev.key !== "?") {
        // typing a few letters jumps to the item that starts with them
        const now = Date.now(), t = typed.current;
        t.text = now - t.at > 900 ? ev.key.toLowerCase() : t.text + ev.key.toLowerCase(); t.at = now;
        const at = entries.findIndex((x) => x.name.toLowerCase().startsWith(t.text));
        if (at >= 0) moveTo(at, { shiftKey: false, ctrlKey: false, metaKey: false });
      }
      else if (ev.key === "Escape") { if (menu) setMenu(null); else if (help) setHelp(false); else setSel(new Set()); }
      else if (ev.key === "?") setHelp((h) => !h);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    window.addEventListener("click", close); window.addEventListener("scroll", close, true); window.addEventListener("resize", close);
    return () => { window.removeEventListener("click", close); window.removeEventListener("scroll", close, true); window.removeEventListener("resize", close); };
  }, [menu]);

  const context = (ev: RMouseEvent, e: Entry | null) => {
    ev.preventDefault(); ev.stopPropagation();
    if (e && !sel.has(e.key)) { setSel(new Set([e.key])); setAnchor(e.key); }
    if (!e) setSel(new Set());
    setMenu({ x: ev.clientX, y: ev.clientY, target: e?.key ?? null });
  };

  // Drag and drop: the dragged items move into the folder they are dropped on.
  const dragStart = (ev: React.DragEvent, e: Entry) => {
    const items = sel.has(e.key) ? chosen : [e];
    if (!items.every(can.move)) { ev.preventDefault(); return; }
    if (!sel.has(e.key)) setSel(new Set([e.key]));
    ev.dataTransfer.setData("application/x-dh-items", JSON.stringify(items.map(ref)));
    ev.dataTransfer.effectAllowed = "move";
  };
  const draggedItems = (ev: React.DragEvent): ItemRef[] | null => {
    if (!ev.dataTransfer.types.includes("application/x-dh-items")) return null;
    const raw = ev.dataTransfer.getData("application/x-dh-items");
    return raw ? JSON.parse(raw) : [];
  };
  const dropTarget = (id: string | null) => ({
    onDragOver: (ev: React.DragEvent) => { if (ev.dataTransfer.types.includes("application/x-dh-items")) { ev.preventDefault(); ev.stopPropagation(); setDropOn(id ?? "root"); } },
    onDragLeave: () => setDropOn((d) => (d === (id ?? "root") ? null : d)),
    onDrop: (ev: React.DragEvent) => {
      const items = draggedItems(ev); setDropOn(null);
      if (!items) return;
      ev.preventDefault(); ev.stopPropagation();
      if (items.length && project) send("move", items, project.id, id);
    },
  });

  const trail: Folder[] = [];
  for (let x = folders.find((y) => y.id === folderId); x; x = folders.find((y) => y.id === x!.parent_id)) trail.unshift(x);
  const sortBy = (col: string) => p.onSort(col, p.sort === col && p.order === "asc" ? "desc" : "asc");
  const arrow = (col: string) => (p.sort === col ? (p.order === "asc" ? " ▲" : " ▼") : "");
  const setViewMode = (v: "list" | "grid") => { setView(v); localStorage.setItem("dh-view", v); };

  const tip = (ok: boolean, why: string, what: string) => (ok ? what : why);
  const none = chosen.length === 0;
  const items: { id: string; label: string; run: () => void; ok: boolean; why: string; danger?: boolean; sep?: boolean }[] = menu?.target === null
    ? [
      { id: "new", label: "New folder", run: newFolder, ok: canAdd, why: "You cannot add to this project" },
      { id: "paste", label: clipboard ? `Paste ${plural(clipboard.items.length, "item")}` : "Paste", run: paste, ok: !!clipboard && canAdd, why: "Nothing to paste" },
      { id: "all", label: "Select all", run: selectAllShown, ok: entries.length > 0, why: "Nothing here", sep: true },
      { id: "refresh", label: "Refresh", run: p.reload, ok: true, why: "" },
    ]
    : [
      { id: "open", label: "Open", run: () => one && open(one), ok: !!one, why: "Select one item to open" },
      { id: "dl", label: "Download", run: download, ok: !!one && dlOk(one), why: isAdmin ? "Select one ready file" : "Needs approval: use Request download", sep: false },
      ...(isAdmin ? [] : [{ id: "ask", label: "Request download…", run: () => askDownload(), ok: canAsk, why: "Select files or folders you cannot download yet" }]),
      { id: "rename", label: "Rename", run: () => startRename(), ok: !!one && can.rename(one), why: one ? "You cannot rename this" : "Select one item", sep: true },
      { id: "cut", label: "Cut", run: () => copyToClip("cut"), ok: allow(can.move), why: "You cannot move this" },
      { id: "copy", label: "Copy", run: () => copyToClip("copy"), ok: allow(can.copy), why: "Only ready files can be copied" },
      { id: "moveto", label: "Move to…", run: () => setPicker("move"), ok: allow(can.move), why: "You cannot move this" },
      { id: "copyto", label: "Copy to…", run: () => setPicker("copy"), ok: allow(can.copy), why: "Only ready files can be copied" },
      { id: "props", label: "Properties", run: () => setDetails(true), ok: !!one, why: "Select one item", sep: true },
      { id: "delete", label: "Delete", run: () => remove(), ok: allow(can.remove), why: "You cannot delete this", danger: true },
    ];

  return (
    <div className={"xp" + (flat ? " flat" : "")}>
      {project && <aside className="xp-tree" aria-label="Folders">
        <button className={"xp-node" + (folderId === null ? " on" : "") + (dropOn === "root" ? " drop" : "")} onClick={() => p.go(null)} {...dropTarget(null)}><Icon name="projects" size={16} /><span>{project.name}</span></button>
        <Tree folders={folders} parent={null} depth={1} current={folderId} go={p.go} dropOn={dropOn} dropTarget={dropTarget} />
      </aside>}
      <section className="xp-main">
        <div className="xp-bar" role="toolbar" aria-label="File actions">
          {!flat && <><button className="btn sm" disabled={!canAdd} title={tip(canAdd, "You cannot add to this project", "New folder")} onClick={newFolder}>New folder</button>
          <span className="xp-sep" /></>}
          <button className="btn sm" disabled={!one || !can.rename(one)} title={tip(!!one && can.rename(one), one ? "You cannot rename this" : "Select one item to rename", "Rename (F2)")} onClick={() => startRename()}>Rename</button>
          <button className="btn sm" disabled={none || !allow(can.move)} title={tip(!none && allow(can.move), flat ? "Open a project to move its files" : none ? "Select items to move" : "You cannot move this", "Move to…")} onClick={() => setPicker("move")}>Move to</button>
          <button className="btn sm" disabled={none || !allow(can.copy)} title={tip(!none && allow(can.copy), none ? "Select files to copy" : "Only ready files can be copied", "Copy to…")} onClick={() => setPicker("copy")}>Copy to</button>
          {(isAdmin || (one && dlOk(one))) && <button className="btn sm" disabled={!one || !dlOk(one)} title={one?.file ? "Download" : "Select one file to download"} onClick={download}>Download</button>}
          {!isAdmin && <button className="btn sm" disabled={!canAsk} title={canAsk ? "Ask for permission to download the selected items" : "Select files or folders you cannot download yet (from one project)"} onClick={() => askDownload()}>Request download</button>}
          {!isAdmin && project && <button className="btn sm" title="Ask for every file in this project" onClick={() => askDownload(true)}>Request whole project</button>}
          <button className="btn sm danger" disabled={none || !allow(can.remove)} title={tip(!none && allow(can.remove), none ? "Select items to delete" : "You do not have permission to delete this", "Delete (Del)")} onClick={() => remove()}>Delete</button>
          <span className="grow" />
          {clipboard && canAdd && <button className="btn sm" onClick={paste} title="Paste (Ctrl+V)">Paste {clipboard.items.length}</button>}
          <button className={"btn sm" + (details ? " on" : "")} aria-pressed={details} disabled={!one} title={one ? "Properties" : "Select one item"} onClick={() => setDetails(!details)}>Details</button>
          <div className="seg" role="group" aria-label="View">
            <button className={view === "list" ? "on" : ""} aria-pressed={view === "list"} onClick={() => setViewMode("list")}>List</button>
            <button className={view === "grid" ? "on" : ""} aria-pressed={view === "grid"} onClick={() => setViewMode("grid")}>Grid</button>
          </div>
          <button className="btn sm" title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts" onClick={() => setHelp(true)}>?</button>
        </div>
        <nav className="xp-crumbs" aria-label="Folder path">
          {project ? <button className={"linkish" + (dropOn === "root" ? " drop" : "")} onClick={() => p.go(null)} {...dropTarget(null)}>{project.name}</button> : <strong>All files</strong>}
          {trail.map((x) => <span key={x.id} className="row" style={{ gap: 8, flexWrap: "nowrap" }}><span className="small">/</span><button className={"linkish" + (dropOn === x.id ? " drop" : "")} onClick={() => p.go(x.id)} {...dropTarget(x.id)}>{x.name}</button></span>)}
          {p.searching && project && <span className="pill grey">Searching the whole project</span>}
        </nav>
        {report && (
          <div className="xp-report" role="alert">
            <div className="row between"><strong>{report.title}</strong><button className="btn sm" onClick={() => setReport(null)}>Dismiss</button></div>
            <ul>{report.lines.slice(0, 12).map((l, i) => <li key={i}>{l}</li>)}</ul>
          </div>
        )}
        <div className="xp-count small" aria-live="polite">
          {sel.size > 0 ? <><strong>{plural(sel.size, "item")} selected</strong>{hiddenSelected > 0 && ` (${hiddenSelected} not shown)`} <button className="linkish" onClick={() => setSel(new Set())}>Clear</button>
            {p.total > files.length && hiddenSelected === 0 && <> · <button className="linkish" onClick={selectAllInFolder}>Select all {p.total} {p.total === 1 ? "file" : "files"} in this {p.searching ? "search" : "folder"}</button></>}</>
            : `${plural(entries.length, "item")} shown${p.total > files.length ? ` · ${p.total} files in total` : ""}`}
          {working && <span className="pill warn" style={{ marginLeft: 8 }}>Working…</span>}
        </div>
        <div className="xp-body">
          <div ref={box} className={"xp-items " + view + (dropOn === "here" ? " drop" : "")} role="listbox" aria-multiselectable="true" aria-label="Files and folders" tabIndex={0}
            onClick={() => { setSel(new Set()); }} onContextMenu={(e) => context(e, null)}>
            {view === "list" && entries.length > 0 && (
              <div className={"xp-row head" + (flat ? " flat" : "")} role="presentation">
                <span><button className="linkish" onClick={(e) => { e.stopPropagation(); sortBy("name"); }}>Name{arrow("name")}</button></span>
                {flat && <span>Project</span>}
                <span><button className="linkish" onClick={(e) => { e.stopPropagation(); sortBy("type"); }}>Type{arrow("type")}</button></span>
                <span className="num"><button className="linkish" onClick={(e) => { e.stopPropagation(); sortBy("size"); }}>Size{arrow("size")}</button></span>
                <span><button className="linkish" onClick={(e) => { e.stopPropagation(); sortBy("modified"); }}>Date modified{arrow("modified")}</button></span>
                <span>Modified by</span>
              </div>
            )}
            {entries.length === 0 && !p.loading && <div className="empty">{p.searching ? "No files match these filters." : flat ? "No files here yet." : folderId ? "This folder is empty." : "This project has no files yet."}</div>}
            {entries.map((e) => {
              const on = sel.has(e.key);
              const type = e.kind === "folder" ? "Folder" : ({ spreadsheet: "Spreadsheet", presentation: "Presentation", pdf: "PDF", word: "Word document", audio: "Audio" } as Record<string, string>)[e.file!.file_type] ?? "File";
              const when = e.kind === "folder" ? e.folder?.updated_at : e.file?.updated_at;
              const who = e.kind === "folder" ? e.folder?.updated_by : e.file?.updated_by ?? e.file?.uploader.name;
              const icon = e.kind === "folder" ? <span className="xp-ico folder"><Icon name="projects" size={18} /></span> : <TypeTag type={e.file!.file_type} />;
              const label = renaming === e.key
                ? <input className="xp-edit" autoFocus value={draft} aria-label="New name" maxLength={200} onFocus={(x) => x.currentTarget.select()} onClick={(x) => x.stopPropagation()} onChange={(x) => setDraft(x.target.value)}
                    onBlur={() => commitRename(e)} onKeyDown={(x) => { if (x.key === "Enter") x.currentTarget.blur(); if (x.key === "Escape") { x.stopPropagation(); setRenaming(null); } }} />
                : <span className="xp-name" title={e.name}>{e.name}{e.file?.status === "processing" && <> <span className="pill warn">Processing</span></>}{e.file?.status === "rejected" && <> <span className="pill bad">Rejected</span></>}{e.file?.download === "pending" && <> <span className="pill warn" title="You asked to download this. It is waiting for approval.">Requested</span></>}{e.file?.download === "granted" && <> <span className="pill good" title="You may download this file for now">Download open</span></>}{e.file?.linked && <> <span className="pill">Google Sheet</span></>}</span>;
              return (
                <div key={e.key} role="option" aria-selected={on} data-key={e.key} className={"xp-row item" + (flat ? " flat" : "") + (cursor === e.key ? " cur" : "") + (on ? " sel" : "") + (dropOn === e.id ? " drop" : "")} draggable={renaming !== e.key}
                  onClick={(ev) => { ev.stopPropagation(); select(e, ev); }} onDoubleClick={() => open(e)} onContextMenu={(ev) => context(ev, e)}
                  onDragStart={(ev) => dragStart(ev, e)} {...(e.kind === "folder" ? dropTarget(e.id) : {})}>
                  <span className="xp-cell name">{icon}{label}</span>
                  {view === "list" ? <>
                    {flat && <span className="small xp-name">{e.file?.project.name}</span>}
                    <span className="small">{type}</span>
                    <span className="num small">{e.kind === "file" ? size(e.file!.size_bytes) : `${plural(e.folder!.file_count, "file")}`}</span>
                    <span className="small num">{when ? day(when) : ""}</span>
                    <span className="small">{who}</span>
                  </> : <span className="small xp-meta">{e.kind === "file" ? size(e.file!.size_bytes) : plural(e.folder!.file_count, "file")}</span>}
                </div>
              );
            })}
          </div>
          {details && one && <Details entry={one} onClose={() => setDetails(false)} />}
        </div>
      </section>

      {menu && (
        <ul className="xp-menu" role="menu" style={placeMenu(menu.x, menu.y, items.length)} onClick={(e) => e.stopPropagation()}>
          {items.map((m) => (
            <li key={m.id} role="none" className={m.sep ? "sep" : ""}>
              <button role="menuitem" className={m.danger ? "danger" : ""} disabled={!m.ok} title={m.ok ? "" : m.why} onClick={() => { setMenu(null); m.run(); }}>{m.label}</button>
            </li>
          ))}
        </ul>
      )}
      {picker && <Picker mode={picker} project={project} folders={folders} current={folderId} count={chosen.length} moving={chosen.filter((e) => e.kind === "folder").map((e) => e.id)}
        onClose={() => setPicker(null)} onPick={(projectId, dest, onConflict) => { setPicker(null); send(picker, chosen.map(ref), projectId, dest, onConflict); }} />}
      {help && <Help onClose={() => setHelp(false)} />}
      {req && <RequestDownload ask={req} onClose={() => setReq(null)} onDone={() => { setSel(new Set()); p.reload(); window.dispatchEvent(new Event("dh-downloads")); }} />}
    </div>
  );
}

function placeMenu(x: number, y: number, rows: number) {
  const w = 210, h = rows * 34 + 16;
  return { left: Math.max(8, Math.min(x, window.innerWidth - w - 8)), top: Math.max(8, Math.min(y, window.innerHeight - h - 8)) };
}

function Tree({ folders, parent, depth, current, go, dropOn, dropTarget }: { folders: Folder[]; parent: string | null; depth: number; current: string | null; go: (id: string | null) => void; dropOn: string | null; dropTarget: (id: string | null) => any }) {
  const kids = folders.filter((f) => f.parent_id === parent).sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true }));
  return <>{kids.map((f) => (
    <div key={f.id}>
      <button className={"xp-node" + (current === f.id ? " on" : "") + (dropOn === f.id ? " drop" : "")} style={{ paddingLeft: 8 + depth * 14 }} onClick={() => go(f.id)} {...dropTarget(f.id)}><Icon name="projects" size={16} /><span>{f.name}</span></button>
      <Tree folders={folders} parent={f.id} depth={depth + 1} current={current} go={go} dropOn={dropOn} dropTarget={dropTarget} />
    </div>
  ))}</>;
}

type Props2 = Record<string, any>;
function Details({ entry, onClose }: { entry: Entry; onClose: () => void }) {
  const [d, setD] = useState<Props2 | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let live = true; setD(null); setErr("");
    api(entry.kind === "file" ? `/files/${entry.id}/properties` : `/folders/${entry.id}/properties`).then((r) => live && setD(r)).catch((e) => live && setErr(e.message));
    return () => { live = false; };
  }, [entry.key]);
  const row = (k: string, v: any) => v !== undefined && v !== "" && v !== null && <><dt>{k}</dt><dd>{v}</dd></>;
  return (
    <aside className="xp-details" aria-label="Details">
      <div className="row between"><strong className="xp-name" title={entry.name}>{entry.name}</strong><button className="btn sm" aria-label="Close details" onClick={onClose}>✕</button></div>
      {err && <div className="error">{err}</div>}
      {d && <dl>
        {row("Kind", d.kind === "folder" ? "Folder" : d.type)}
        {row("Location", d.location)}
        {row("Size", d.size_bytes !== undefined ? size(d.size_bytes) : undefined)}
        {row("Contains", d.kind === "folder" ? `${plural(d.files, "file")}, ${plural(d.folders, "folder")}` : undefined)}
        {row("Created", d.kind === "folder" ? (d.created_at ? day(d.created_at) : "") : day(d.uploaded_at))}
        {row("Created by", d.created_by ?? d.uploaded_by)}
        {row("Modified", d.updated_at ? day(d.updated_at) : "")}
        {row("Modified by", d.updated_by)}
        {row("Version", d.version)}
        {row("Project", d.project)}
        {row("Your access", d.access)}
        {row("You can", Object.entries(d.can).filter(([, v]) => v).map(([k]) => k).join(", "))}
      </dl>}
    </aside>
  );
}

function Picker({ mode, project, folders, current, count, moving, onClose, onPick }: { mode: "move" | "copy"; project: Project | null; folders: Folder[]; current: string | null; count: number; moving: string[]; onClose: () => void; onPick: (projectId: string, dest: string | null, onConflict: string) => void }) {
  const dlg = useRef<HTMLDialogElement>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [pid, setPid] = useState(project?.id ?? "");
  const [tree, setTree] = useState<Folder[]>(folders);
  const [dest, setDest] = useState<string | null>(mode === "move" ? current : null);
  const [both, setBoth] = useState(false);
  useEffect(() => { dlg.current?.showModal(); if (mode === "copy") api<Project[]>("/projects").then((r) => { const ok = r.filter((x) => x.can_upload && !x.archived); setProjects(ok); setPid((cur) => cur || ok[0]?.id || ""); }).catch(() => {}); }, []);
  useEffect(() => { setDest(null); if (!pid) setTree([]); else if (pid === project?.id) setTree(folders); else api<Folder[]>(`/projects/${pid}/folders`).then(setTree).catch(() => setTree([])); }, [pid]);
  // A folder cannot go into itself or into a folder inside it.
  const blocked = new Set<string>();
  if (mode === "move") { const stack = [...moving]; while (stack.length) { const id = stack.pop()!; blocked.add(id); tree.filter((f) => f.parent_id === id).forEach((f) => stack.push(f.id)); } }
  const nodes = (parent: string | null, depth: number): JSX.Element[] => tree.filter((f) => f.parent_id === parent).sort((a, b) => a.name.localeCompare(b.name)).flatMap((f) => [
    <button key={f.id} type="button" disabled={blocked.has(f.id)} className={"xp-node" + (dest === f.id ? " on" : "")} style={{ paddingLeft: 8 + depth * 16 }} onClick={() => setDest(f.id)}><Icon name="projects" size={16} /><span>{f.name}</span></button>,
    ...nodes(f.id, depth + 1)]);
  const target = pid === project?.id ? project.name : projects.find((x) => x.id === pid)?.name ?? "";
  return (
    <dialog ref={dlg} className="dlg" aria-labelledby="pick-title" onClose={onClose} onClick={(e) => e.target === dlg.current && onClose()}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); onPick(pid, dest, both ? "keep_both" : "skip"); }}>
        <h2 id="pick-title">{mode === "move" ? "Move" : "Copy"} {count} {count === 1 ? "item" : "items"} to…</h2>
        {mode === "copy" && projects.length > 0 && <label className="field">Project<select value={pid} onChange={(e) => setPid(e.target.value)}>{projects.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>}
        <div className="xp-pick" role="tree">
          <button type="button" className={"xp-node" + (dest === null ? " on" : "")} onClick={() => setDest(null)}><Icon name="projects" size={16} /><span>{target} (top level)</span></button>
          {nodes(null, 1)}
        </div>
        <label className="row small" style={{ gap: 8 }}><input type="checkbox" checked={both} onChange={(e) => setBoth(e.target.checked)} /> If a name is already taken there, keep both (add a number)</label>
        <div className="actions"><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn pri" disabled={!pid}>{mode === "move" ? "Move here" : "Copy here"}</button></div>
      </form>
    </dialog>
  );
}

function Help({ onClose }: { onClose: () => void }) {
  const dlg = useRef<HTMLDialogElement>(null);
  useEffect(() => { dlg.current?.showModal(); }, []);
  return (
    <dialog ref={dlg} className="dlg" aria-labelledby="help-title" onClose={onClose} onClick={(e) => e.target === dlg.current && onClose()}>
      <h2 id="help-title">Keyboard shortcuts</h2>
      <dl className="xp-keys">{SHORTCUTS.map(([k, v]) => <div key={k}><dt><kbd>{k}</kbd></dt><dd>{v}</dd></div>)}</dl>
      <div className="actions"><button className="btn pri" autoFocus onClick={onClose}>Close</button></div>
    </dialog>
  );
}
