// The chosen theme is kept on the page as data-theme, and in localStorage so that the very first
// paint (see index.html) already has it. "system" removes the attribute and the browser decides.
export type Theme = "light" | "dark" | "system";

export function applyTheme(t: Theme) {
  const root = document.documentElement;
  if (t === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", t);
  try { localStorage.setItem("dh-theme", t); } catch { /* private mode: the saved choice still applies after sign-in */ }
}

/** Says whether the page is dark, now and whenever that changes. Returns the way to stop. */
export function watchDark(tell: (dark: boolean) => void): () => void {
  const root = document.documentElement, system = window.matchMedia("(prefers-color-scheme: dark)");
  const check = () => { const t = root.getAttribute("data-theme"); tell(t ? t === "dark" : system.matches); };
  const seen = new MutationObserver(check);
  seen.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
  system.addEventListener("change", check);
  check();
  return () => { seen.disconnect(); system.removeEventListener("change", check); root.classList.remove("univer-dark"); };
}
