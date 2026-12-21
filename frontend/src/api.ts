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
  const res = await fetch("/api" + path, { method: opts.method ?? "GET", headers, body, credentials: "same-origin" });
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

export type Me = { id: string; email: string; name: string; department: string; system_role: "admin" | "manager" | "user"; is_project_manager: boolean; group_ids: string[] };
export type Project = { id: string; name: string; description: string; archived: boolean; group: { id: string; name: string }; my_level: number; my_role: string; can_upload: boolean; file_count: number; total_bytes: number; member_count: number };
export type FileRow = { id: string; name: string; file_type: string; size_bytes: number; status: string; status_note: string; extraction_failed: boolean; current_version: number; uploaded_at: string; updated_at: string; deleted_at: string | null; uploader: { id: string; name: string }; project: { id: string; name: string }; tags: string[]; folder_id: string | null; linked?: boolean; can_edit: boolean; snippet?: string | null; purge_after?: string };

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

export const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
export const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export type Folder = { id: string; name: string; parent_id: string | null; file_count: number };
export type FileBrief = { id: string; name: string; uploader: string; uploaded_at: string; can_edit: boolean };
export type Finding = { id: string; kind: "similar_content" | "repeated_rows" | "row_overlap" | "row_conflict"; count: number; total: number; created_at: string; examples: any[]; project: { id: string; name: string }; file: FileBrief; other: FileBrief | null; can_decide: boolean };
