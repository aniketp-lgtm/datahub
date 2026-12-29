// One place for every call to the API.
export class ApiError extends Error {
  status: number;
  data: any;
  constructor(status: number, message: string, data: any) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

function messageOf(detail: any, status: number): string {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail.message === "string") return detail.message;
  if (Array.isArray(detail) && detail[0]?.msg) return detail.map((d: any) => d.msg).join("; ");
  return `Something went wrong (${status})`;
}

export async function api<T = any>(path: string, opts: { method?: string; json?: any; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = { "X-DataHub": "1" };
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) body = opts.form;
  // A reading request that gets no answer (the free test server asleep or busy) is tried again, a few times, with a
  // notice on screen. Requests that change something are never repeated on their own: they could be applied twice.
  const reading = (opts.method ?? "GET") === "GET";
  const tries = reading ? 4 : 1;
  const waits = [2000, 5000, 10000];
  let res: Response | null = null;
  let failure = "";
  for (let attempt = 0; attempt < tries && !res; attempt++) {
    if (attempt > 0) {
      window.dispatchEvent(new CustomEvent("dh-waking", { detail: true }));
      await new Promise((r) => window.setTimeout(r, waits[attempt - 1]));
    }
    // Each try is given up after 25 seconds (a minute for one-off requests); uploads are not cut off.
    const ctl = new AbortController();
    const timer = opts.form ? 0 : window.setTimeout(() => ctl.abort(), reading ? 25_000 : 60_000);
    try {
      const r = await fetch("/api" + path, { method: opts.method ?? "GET", headers, body, credentials: "same-origin", signal: ctl.signal });
      if (reading && [502, 503, 504].includes(r.status) && attempt < tries - 1) { failure = "The server is starting up."; continue; }
      res = r;
    } catch (e: any) {
      failure = e?.name === "AbortError"
        ? "The server did not answer in time. On the free test setup it may be waking up or busy; wait a moment and try again."
        : "Could not reach the server. Check your connection and try again.";
    } finally {
      if (timer) window.clearTimeout(timer);
    }
  }
  if (tries > 1) window.dispatchEvent(new CustomEvent("dh-waking", { detail: false }));
  if (!res) throw new ApiError(0, failure, null);
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("dh-logout"));
    throw new ApiError(res.status, messageOf(data?.detail, res.status), data?.detail);
  }
  return data as T;
}

export const query = (params: Record<string, any>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== null && v !== undefined) q.set(k, String(v));
  const s = q.toString();
  return s ? "?" + s : "";
};

export type Prefs = { theme: "light" | "dark" | "system"; timezone: string; date_format: "dmy" | "mdy" | "ymd"; time_format: "12h" | "24h"; notify_access: boolean; notify_files: boolean };
export type Me = { notice_needed: boolean; avatar: number | null; prefs: Prefs; id: string; email: string; name: string; department: string; system_role: "admin" | "manager" | "user"; is_project_manager: boolean; group_ids: string[] };
export type Project = { pinned?: boolean; id: string; name: string; description: string; archived: boolean; group: { id: string; name: string }; my_level: number; my_role: string; can_upload: boolean; file_count: number; total_bytes: number; member_count: number };
export type FileRow = { id: string; name: string; file_type: string; size_bytes: number; status: string; status_note: string; extraction_failed: boolean; current_version: number; uploaded_at: string; updated_at: string; deleted_at: string | null; uploader: { id: string; name: string }; project: { id: string; name: string }; tags: string[]; folder_id: string | null; linked?: boolean; can_edit: boolean; download?: "free" | "granted" | "pending" | "none"; updated_by?: string; snippet?: string | null; purge_after?: string };

export const TYPE_LABEL: Record<string, [string, string, string]> = {
  spreadsheet: ["Spreadsheet", "XLS", "t-sheet"],
  presentation: ["Presentation", "PPT", "t-slides"],
  pdf: ["PDF", "PDF", "t-pdf"],
  word: ["Word", "DOC", "t-word"],
  audio: ["Audio", "AUD", "t-audio"],
};

export function size(bytes: number): string {
  if (bytes < 1024) return bytes + " B";
  const units = ["KB", "MB", "GB"];
  let v = bytes / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return (v < 10 ? v.toFixed(1) : Math.round(v)) + " " + units[i];
}

// Dates follow the person's Settings (time zone, date order, 12/24-hour clock).
let fmt = { timezone: "", date_format: "dmy", time_format: "24h" };
export const setFormat = (p: { timezone: string; date_format: string; time_format: string }) => { fmt = p; };
function bits(iso: string, o: Intl.DateTimeFormatOptions): Record<string, string> {
  const out: Record<string, string> = {};
  const opts: Intl.DateTimeFormatOptions = { ...o, hour12: fmt.time_format === "12h" };
  if (fmt.timezone) opts.timeZone = fmt.timezone;
  for (const p of new Intl.DateTimeFormat("en-US", opts).formatToParts(new Date(iso))) out[p.type] = p.value;
  return out;
}
const dayText = (b: Record<string, string>, year: boolean, numeric: boolean) => {
  if (fmt.date_format === "ymd") return `${b.year}-${b.month}-${b.day}`;
  if (fmt.date_format === "mdy") return `${b.month} ${b.day}${year ? ", " + b.year : ""}`;
  return `${b.day} ${b.month}${year ? " " + b.year : ""}`;
};
export const day = (iso: string) => {
  const ymd = fmt.date_format === "ymd";
  return dayText(bits(iso, { day: ymd ? "2-digit" : "numeric", month: ymd ? "2-digit" : "short", year: "numeric" }), true, ymd);
};
export const when = (iso: string) => {
  const ymd = fmt.date_format === "ymd";
  const b = bits(iso, { day: ymd ? "2-digit" : "numeric", month: ymd ? "2-digit" : "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const t = fmt.time_format === "12h" ? `${b.hour}:${b.minute} ${b.dayPeriod ?? ""}`.trim() : `${b.hour === "24" ? "00" : b.hour}:${b.minute}`;
  return `${dayText(b, ymd, ymd)} ${t}`;
};

export type Folder = { id: string; name: string; parent_id: string | null; file_count: number; created_at?: string; updated_at?: string; updated_by?: string; can_manage?: boolean };
export type ItemRef = { kind: "file" | "folder"; id: string };
export type BulkResult = { results: { kind: string; id: string; name: string; ok: boolean; error: string }[]; done: number; failed: number };
export type FileBrief = { id: string; name: string; uploader: string; uploaded_at: string; can_edit: boolean };
export type Finding = { id: string; kind: "similar_content" | "repeated_rows" | "row_overlap" | "row_conflict"; count: number; total: number; created_at: string; examples: any[]; project: { id: string; name: string }; file: FileBrief; other: FileBrief | null; can_decide: boolean };
