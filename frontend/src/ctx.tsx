import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Me } from "./api";

export type Ctx = { me: Me; config: { test_mode: boolean; max_upload_mb: number; temporary_storage: boolean; assistant?: boolean; email?: boolean }; toast: (m: string) => void; refreshMe: () => void;
  /** Asks the person to confirm. Resolves true only when they press the action button. */
  confirm: (message: string, opts?: { title?: string; action?: string; danger?: boolean }) => Promise<boolean>;
  /** Asks for one line of text. Resolves null when cancelled. */
  ask: (title: string, initial?: string, opts?: { label?: string; action?: string; share?: { email: string; role: string } }) => Promise<string | null> };
export const AppCtx = createContext<Ctx>(null as any);
export const useApp = () => useContext(AppCtx);

/** Loads data, and reloads when `deps` change or reload() is called. */
export function useLoad<T>(fn: () => Promise<T>, deps: any[]): { data: T | null; error: string; loading: boolean; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setLoading(true);
    fn().then((d) => { if (live) { setData(d); setError(""); } })
      .catch((e) => { if (live) setError(e.message); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

export function Status({ error, loading }: { error: string; loading: boolean }) {
  if (error) return <div className="error" role="alert">{error}</div>;
  if (loading) return <div className="card skel" role="status" aria-label="Loading"><i /><i /><i /><i /><i /></div>;
  return null;
}

export function TypeTag({ type }: { type: string }) {
  const map: Record<string, [string, string]> = { spreadsheet: ["XLS", "t-sheet"], presentation: ["PPT", "t-slides"], pdf: ["PDF", "t-pdf"], word: ["DOC", "t-word"], audio: ["AUD", "t-audio"] };
  const [label, cls] = map[type] ?? ["?", ""];
  return <span className={"tag " + cls} aria-hidden="true">{label}</span>;
}
