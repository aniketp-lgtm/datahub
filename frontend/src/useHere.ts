// While a master sheet is open: who else has it open, and whether it was rebuilt or commented on.
import { useEffect, useRef, useState } from "react";
import { api } from "./api";

export type Here = { people: string[]; stamp: string; comments: string };
const EVERY = 10_000;

export default function useHere(projects: string, refresh: number): Here | null {
  const [here, setHere] = useState<Here | null>(null);
  const last = useRef("");
  useEffect(() => { setHere(null); last.current = ""; }, [projects]);
  useEffect(() => {
    if (!projects) return;
    let live = true;
    const ask = () => {
      if (document.hidden) return;
      api<Here>(`/master-here?projects=${projects}`, { method: "POST" }).then((r) => {
        const text = JSON.stringify(r);
        if (live && text !== last.current) { last.current = text; setHere(r); }
      }).catch(() => {});
    };
    ask();
    const timer = window.setInterval(ask, EVERY);
    document.addEventListener("visibilitychange", ask);
    return () => { live = false; window.clearInterval(timer); document.removeEventListener("visibilitychange", ask); };
  }, [projects, refresh]);
  return here;
}
