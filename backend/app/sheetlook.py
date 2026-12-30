"""How a linked sheet looks (formatting, merged and frozen cells, dropdowns), and the changes DataHub can ask
Google to make to it. Reading is kept small: each distinct style once, then which cells use it."""
from fastapi import HTTPException

LOOK_CELLS = 60_000     # larger sheets are read without formatting, to stay within the server's memory
FONTS = ("Arial", "Times New Roman", "Courier New", "Verdana", "Georgia")
NUMBERS = {"plain": None, "number": ("NUMBER", "#,##0.00"), "percent": ("PERCENT", "0.00%"),
           "currency": ("CURRENCY", "[$₹]#,##,##0.00"), "date": ("DATE", "dd/mm/yyyy"), "text": ("TEXT", "@")}
RULES = {"greater": "NUMBER_GREATER", "less": "NUMBER_LESS", "contains": "TEXT_CONTAINS", "equals": "TEXT_EQ",
         "empty": "BLANK"}


def _hex(colour: dict | None) -> str:
    return "#" + "".join(f"{round((colour or {}).get(k, 0) * 255):02x}" for k in ("red", "green", "blue"))


def _rgb(text: str) -> dict:
    return {"rgbColor": {k: int(text[i:i + 2], 16) / 255 for k, i in (("red", 1), ("green", 3), ("blue", 5))}}


def _style(f: dict) -> dict:
    """Only what differs from a blank cell."""
    out, t = {}, f.get("textFormat", {})
    for key, short in (("bold", "b"), ("italic", "i"), ("underline", "u"), ("strikethrough", "s")):
        if t.get(key):
            out[short] = 1
    if t.get("fontFamily") not in (None, "Arial"):
        out["font"] = t["fontFamily"]
    if t.get("fontSize") not in (None, 10):
        out["size"] = t["fontSize"]
    if "foregroundColor" in t and _hex(t["foregroundColor"]) != "#000000":
        out["color"] = _hex(t["foregroundColor"])
    if "backgroundColor" in f and _hex(f["backgroundColor"]) != "#ffffff":
        out["bg"] = _hex(f["backgroundColor"])
    for key, short in (("horizontalAlignment", "h"), ("verticalAlignment", "v")):
        if f.get(key) and not (short == "v" and f[key] == "BOTTOM"):
            out[short] = f[key][0]
    if f.get("wrapStrategy") == "WRAP":
        out["wrap"] = 1
    edges = "".join(k[0] for k in ("top", "right", "bottom", "left")
                    if f.get("borders", {}).get(k, {}).get("style", "NONE") != "NONE")
    if edges:
        out["edges"] = edges
    return out


def look(sheet: dict) -> dict:
    """One tab's appearance, from the API's answer. Empty when the tab is plain."""
    data = (sheet.get("data") or [{}])[0]
    styles, seen, cells, rules = [], {}, [], []
    for r, row in enumerate(data.get("rowData", [])):
        for c, cell in enumerate(row.get("values", [])):
            style = _style(cell.get("effectiveFormat", {}))
            if style:
                key = tuple(sorted(style.items()))
                if key not in seen:
                    seen[key] = len(styles)
                    styles.append(style)
                cells.append([r, c, seen[key]])
            check = cell.get("dataValidation", {}).get("condition", {})
            if check.get("type") == "BOOLEAN":
                rules.append([r, c, None])
            elif check.get("type") == "ONE_OF_LIST":
                rules.append([r, c, [v.get("userEnteredValue", "") for v in check.get("values", [])]])
    out = {}
    if cells:
        out.update(styles=styles, cells=cells)
    if rules:
        out["lists"] = rules
    widths = {str(i): m["pixelSize"] for i, m in enumerate(data.get("columnMetadata", [])) if m.get("pixelSize", 100) != 100}
    heights = {str(i): m["pixelSize"] for i, m in enumerate(data.get("rowMetadata", [])) if m.get("pixelSize", 21) != 21}
    if widths:
        out["widths"] = widths
    if heights:
        out["heights"] = heights
    if sheet.get("merges"):
        out["merges"] = [[m.get("startRowIndex", 0), m.get("startColumnIndex", 0),
                          m.get("endRowIndex", 1) - 1, m.get("endColumnIndex", 1) - 1] for m in sheet["merges"]]
    grid = sheet.get("properties", {}).get("gridProperties", {})
    if grid.get("frozenRowCount") or grid.get("frozenColumnCount"):
        out["frozen"] = [grid.get("frozenRowCount", 0), grid.get("frozenColumnCount", 0)]
    if sheet.get("conditionalFormats"):
        out["highlights"] = len(sheet["conditionalFormats"])
    return out


def request(op: str, sid: int, body, tab: dict) -> tuple[list[dict], str]:
    """The requests Google is sent for a change of appearance or a tidy-up of a block, and words for the log."""
    rows = tab["rows"]
    value = lambda r, c: rows[r][c] if r < len(rows) and c < len(rows[r]) else ""
    area = {"sheetId": sid, "startRowIndex": body.index, "endRowIndex": body.index + body.count,
            "startColumnIndex": body.col, "endColumnIndex": body.col + body.width}
    where = f"{tab['title']}!{_a1(body.index, body.col)}:{_a1(body.index + body.count - 1, body.col + body.width - 1)}"

    def repeat(cell: dict, fields: str) -> list[dict]:
        return [{"repeatCell": {"range": area, "cell": cell, "fields": fields}}]

    if op == "format":
        f, fields, text = {}, [], {}
        for name in ("bold", "italic", "underline", "strikethrough"):
            if getattr(body, name) is not None:
                text[name] = getattr(body, name)
        if body.size:
            text["fontSize"] = body.size
        if body.font:
            if body.font not in FONTS:
                raise HTTPException(400, "That font is not available")
            text["fontFamily"] = body.font
        if body.color:
            text["foregroundColorStyle"] = _rgb(body.color)
        fields += [f"userEnteredFormat.textFormat.{k}" for k in text]
        if text:
            f["textFormat"] = text
        if body.background:
            f["backgroundColorStyle"] = _rgb(body.background)
            fields.append("userEnteredFormat.backgroundColorStyle")
        for key, chosen in (("horizontalAlignment", body.align), ("verticalAlignment", body.valign)):
            if chosen:
                f[key] = chosen
                fields.append(f"userEnteredFormat.{key}")
        if body.wrap is not None:
            f["wrapStrategy"] = "WRAP" if body.wrap else "OVERFLOW_CELL"
            fields.append("userEnteredFormat.wrapStrategy")
        if body.number:
            kind = NUMBERS.get(body.number)
            if kind:
                f["numberFormat"] = {"type": kind[0], "pattern": kind[1]}
            fields.append("userEnteredFormat.numberFormat")
        if not fields:
            raise HTTPException(400, "Nothing to change")
        return repeat({"userEnteredFormat": f}, ",".join(fields)), f"{where} formatted"
    if op == "clear_format":
        return repeat({}, "userEnteredFormat"), f"{where} formatting cleared"
    if op == "clear_all":
        return repeat({}, "userEnteredFormat,userEnteredValue"), f"{where} cleared, values and formatting"
    if op in ("resize", "autofit"):
        kind = {"rows": "ROWS", "cols": "COLUMNS"}.get(body.name)
        if not kind:
            raise HTTPException(400, "Rows or columns?")
        noun = "row heights" if kind == "ROWS" else "column widths"
        if op == "autofit":
            start = body.index if kind == "ROWS" else body.col
            span = {"sheetId": sid, "dimension": kind, "startIndex": start,
                    "endIndex": start + (body.count if kind == "ROWS" else body.width)}
            return [{"autoResizeDimensions": {"dimensions": span}}], f"{tab['title']}: {noun} fitted to the data"
        if not body.sizes or any(not (0 <= i < 100_000 and 2 <= px <= 2000) for i, px in body.sizes.items()):
            raise HTTPException(400, "That size is not possible")
        runs = []                                   # neighbours of one size go together
        for i, px in sorted(body.sizes.items()):
            if runs and runs[-1][1] == i and runs[-1][2] == px:
                runs[-1][1] = i + 1
            else:
                runs.append([i, i + 1, px])
        return [{"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": kind, "startIndex": a, "endIndex": b},
                                               "properties": {"pixelSize": px}, "fields": "pixelSize"}}
                for a, b, px in runs], f"{tab['title']}: {noun} changed"
    if op == "borders":
        line = {"style": "SOLID" if body.name != "none" else "NONE"}
        edges = ("top", "bottom", "left", "right") + (("innerHorizontal", "innerVertical") if body.name != "outer" else ())
        return [{"updateBorders": {"range": area, **{e: line for e in edges}}}], f"{where} borders changed"
    if op == "merge":
        lost = sum(1 for r in range(body.index, body.index + body.count) for c in range(body.col, body.col + body.width)
                   if (r, c) != (body.index, body.col) and value(r, c))
        if lost:
            raise HTTPException(409, "Merging keeps only the top left value, and other cells here are filled. Empty them first.")
        return [{"mergeCells": {"range": area, "mergeType": "MERGE_ALL"}}], f"{where} merged"
    if op == "unmerge":
        return [{"unmergeCells": {"range": area}}], f"{where} unmerged"
    if op == "sort":
        spec = {"dimensionIndex": body.by, "sortOrder": "DESCENDING" if body.name == "desc" else "ASCENDING"}
        return [{"sortRange": {"range": area, "sortSpecs": [spec]}}], f"{where} sorted"
    if op == "freeze":
        grid = {"frozenRowCount": body.index, "frozenColumnCount": body.col}
        return [{"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": grid},
                                           "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}}], \
            f"{tab['title']}: frozen rows and columns changed"
    if op == "checkbox":
        return [{"setDataValidation": {"range": area, "rule": {"condition": {"type": "BOOLEAN"}}}}], f"{where} made checkboxes"
    if op == "dropdown":
        choices = [v.strip() for v in body.values if v.strip()]
        if not choices:
            raise HTTPException(400, "Give the choices for the dropdown")
        condition = {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in choices]}
        return [{"setDataValidation": {"range": area, "rule": {"condition": condition, "showCustomUi": True,
                                                                "strict": True}}}], f"{where} given a dropdown"
    if op == "no_validation":
        return [{"setDataValidation": {"range": area}}], f"{where} dropdown or checkbox removed"
    if op == "dedupe":
        return [{"deleteDuplicates": {"range": area}}], f"{where} duplicate rows removed"
    if op == "split":
        if body.width != 1:
            raise HTTPException(400, "Select cells in one column to split")
        if any(value(r, c) for r in range(body.index, body.index + body.count) for c in range(body.col + 1, body.col + 6)):
            raise HTTPException(409, "Splitting writes into the columns to the right, and some of them are filled. Insert empty columns first.")
        return [{"textToColumns": {"source": area, "delimiterType": "AUTODETECT"}}], f"{where} split into columns"
    if op == "highlight":
        kind = RULES.get(body.name)
        if not kind or not body.background:
            raise HTTPException(400, "Choose a condition and a colour")
        condition = {"type": kind, **({} if kind == "BLANK" else {"values": [{"userEnteredValue": (body.values or [""])[0]}]})}
        if kind != "BLANK" and condition["values"][0]["userEnteredValue"].startswith("="):
            raise HTTPException(400, "A formula cannot be used as the condition")
        rule = {"ranges": [area], "booleanRule": {"condition": condition, "format": {"backgroundColorStyle": _rgb(body.background)}}}
        return [{"addConditionalFormatRule": {"rule": rule, "index": 0}}], f"{where} highlighting rule added"
    if op == "clear_highlights":
        count = tab.get("look", {}).get("highlights", 0)
        if not count:
            raise HTTPException(400, "This tab has no highlighting rules")
        return [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}}] * count, f"{tab['title']}: highlighting rules removed"
    raise HTTPException(400, "Unknown change")


def _a1(row: int, col: int) -> str:
    letters, n = "", col + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


OPS = ("format", "clear_format", "borders", "merge", "unmerge", "sort", "freeze", "checkbox", "dropdown",
       "no_validation", "dedupe", "split", "highlight", "clear_highlights", "clear_all", "resize", "autofit")
