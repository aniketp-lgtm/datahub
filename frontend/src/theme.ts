// The chosen theme is kept on the page as data-theme, and in localStorage so that the very first
// paint (see index.html) already has it. "system" removes the attribute and the browser decides.
export type Theme = "light" | "dark" | "system";

export function applyTheme(t: Theme) {
  const root = document.documentElement;
  if (t === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", t);
  try { localStorage.setItem("dh-theme", t); } catch { /* private mode: the saved choice still applies after sign-in */ }
}
