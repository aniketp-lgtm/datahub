// The filter and sort state of the searchable table, shared by the column menu and the page.
export type Cond = { op: string; a: string; b: string };
export type Filter =
  | { col: number; op: "in" | "not_in"; values: string[] }           // ticked (in) or unticked (not_in) entries of the values list
  | { col: number; op: "cond"; join: "and" | "or"; conds: Cond[] };
export type Sort = { col: number; dir: "asc" | "desc" };
export type ColType = "text" | "number" | "date";
export type Value = { v: string; n: number; d?: string };

// how many boxes each condition needs, and what goes in them
export type Op = { op: string; label: string; boxes: 0 | 1 | 2; input?: "number" | "date" | "text" };
const EMPTY: Op[] = [{ op: "empty", label: "is empty", boxes: 0 }, { op: "filled", label: "is not empty", boxes: 0 },
  { op: "repeated", label: "is repeated", boxes: 0 }, { op: "unique", label: "appears only once", boxes: 0 }];
export const OPS: Record<ColType, Op[]> = {
  text: [...["contains:contains", "not_contains:does not contain", "starts:starts with", "ends:ends with", "eq:is exactly", "neq:is not"]
    .map((x): Op => { const [op, label] = x.split(":"); return { op, label, boxes: 1, input: "text" }; }), ...EMPTY],
  number: [...["eq:is equal to", "neq:is not equal to", "gt:is greater than", "gte:is greater than or equal to", "lt:is less than", "lte:is less than or equal to"]
    .map((x): Op => { const [op, label] = x.split(":"); return { op, label, boxes: 1, input: "number" }; }),
    { op: "between", label: "is between", boxes: 2, input: "number" }, { op: "top", label: "top N", boxes: 1, input: "number" },
    { op: "bottom", label: "bottom N", boxes: 1, input: "number" }, { op: "above_avg", label: "above average", boxes: 0 },
    { op: "below_avg", label: "below average", boxes: 0 }, ...EMPTY],
  date: [{ op: "on", label: "is on", boxes: 1, input: "date" }, { op: "before", label: "is before", boxes: 1, input: "date" },
    { op: "after", label: "is after", boxes: 1, input: "date" }, { op: "between", label: "is between", boxes: 2, input: "date" },
    ...["today:today", "yesterday:yesterday", "this_week:this week", "last_week:last week", "this_month:this month", "last_month:last month", "this_year:this year", "last_year:last year"]
      .map((x): Op => { const [op, label] = x.split(":"); return { op, label, boxes: 0 }; }),
    { op: "last_days", label: "in the last N days", boxes: 1, input: "number" }, ...EMPTY],
};

export const SORT_LABELS: Record<ColType, [string, string]> = {
  text: ["Sort A → Z", "Sort Z → A"], number: ["Sort smallest → largest", "Sort largest → smallest"], date: ["Sort oldest → newest", "Sort newest → oldest"],
};

export const complete = (c: Cond, type: ColType) => {
  const o = OPS[type].find((x) => x.op === c.op);
  return !!o && (o.boxes === 0 || c.a.trim() !== "" || (o.boxes === 2 && c.b.trim() !== ""));
};

export function describe(f: Filter, name: string, type: ColType): string {
  if (f.op === "cond")
    return `${name} ` + f.conds.map((c) => {
      const o = OPS[type].find((x) => x.op === c.op);
      if (!o) return "";
      const label = o.op === "top" ? `top ${c.a}` : o.op === "bottom" ? `bottom ${c.a}` : o.op === "last_days" ? `in the last ${c.a} days` : o.label;
      if (["top", "bottom", "last_days"].includes(o.op) || o.boxes === 0) return label;
      return o.boxes === 2 ? `${label} ${c.a || "…"} and ${c.b || "…"}` : `${label} “${c.a}”`;
    }).join(` ${f.join} `);
  const shown = f.values.map((v) => v || "(Blanks)");
  const list = shown.length > 3 ? `${shown.slice(0, 3).join(", ")} and ${shown.length - 3} more` : shown.join(", ");
  return f.op === "in" ? `${name}: ${list}` : `${name}: all except ${list}`;
}

export type Rule = Cond & { col: number };
export type Group = { join: "and" | "or"; rules: Rule[] };

export function describeGroups(groups: Group[], join: "and" | "or", col: (i: number) => { name: string; type: ColType }): string {
  const one = (g: Group) => g.rules.map((r) => describe({ col: r.col, op: "cond", join: "and", conds: [r] }, col(r.col).name, col(r.col).type)).join(` ${g.join} `);
  return groups.map((g) => (groups.length > 1 && g.rules.length > 1 ? `(${one(g)})` : one(g))).join(` ${join} `);
}

export type Highlight = Rule & { colour: "yellow" | "green" | "red" | "blue" | "purple"; target: "cell" | "row" };
