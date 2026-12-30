// Moving a copied formula's references, as a spreadsheet does: A1 moves, $A$1 stays. Text in quotes and tab
// names are left alone.
const TOKEN = /("(?:[^"]|"")*"|'(?:[^']|'')*')|(\$?)\b([A-Za-z]{1,3})(\$?)(\d+)\b(?![\w(!])|\b(\$?)([A-Za-z]{1,3}):(\$?)([A-Za-z]{1,3})\b(?![\w(!])|(\$?)\b(\d+):(\$?)(\d+)\b/g;

const toNumber = (col: string) => [...col.toUpperCase()].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
const toName = (n: number) => { let s = ""; while (n > 0) { s = String.fromCharCode(65 + ((n - 1) % 26)) + s; n = Math.floor((n - 1) / 26); } return s; };

export function shiftFormula(formula: string, rows: number, cols: number): string {
  if (!rows && !cols) return formula;
  const column = (fixed: string, name: string) => (fixed ? fixed + name : toNumber(name) + cols > 0 ? toName(toNumber(name) + cols) : "#REF!");
  const row = (fixed: string, n: string) => (fixed ? fixed + n : Number(n) + rows > 0 ? String(Number(n) + rows) : "#REF!");
  return formula.replace(TOKEN, (all, quoted, c$, c, r$, r, a$, a, b$, b, m$, m, n$, n) => {
    if (quoted) return all;
    if (c) return column(c$, c) + row(r$, r);
    if (a) return `${column(a$, a)}:${column(b$, b)}`;
    return `${row(m$, m)}:${row(n$, n)}`;
  });
}
