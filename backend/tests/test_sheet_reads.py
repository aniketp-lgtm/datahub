"""Google allows 60 reads a minute for the whole site: a sheet costs one, and automatic refreshing holds back."""
from app import registers, sheetlink

GRID = {"properties": {"title": "Book"}, "sheets": [
    {"properties": {"title": "A"}, "data": [{"rowData": [
        {"values": [{"formattedValue": "Name"}, {"formattedValue": "Total"}, {}]},
        {},
        {"values": [{"formattedValue": "Ada"}, {"formattedValue": "3", "userEnteredValue": {"formulaValue": "=1+2"}}]},
        {"values": [{}, {}]}]}]},
    {"properties": {"title": "Chart", "sheetType": "OBJECT"}},
    {"properties": {"title": "Empty"}, "data": [{}]}]}


def _client(answer, calls):
    c = sheetlink.SheetClient.__new__(sheetlink.SheetClient)
    c._call = lambda method, path, **kw: calls.append(method) or answer
    return c


def test_a_whole_sheet_and_one_cell_each_cost_one_read():
    calls = []
    title, tabs = _client(GRID, calls).read()
    assert title == "Book" and calls == ["GET"]
    assert tabs == [{"title": "A", "rows": [["Name", "Total"], [], ["Ada", "3"]], "formulas": [[2, 1, "=1+2"]]},
                    {"title": "Empty", "rows": [], "formulas": []}]
    one = {"sheets": [{"data": [{"rowData": [{"values": [{"formattedValue": "3", "userEnteredValue": {"formulaValue": "=1+2"}}]}]}]}]}
    assert _client(one, calls).cell("A", 0, 0) == ("3", True)
    assert _client({"sheets": [{"data": [{}]}]}, calls).cell("A", 9, 9) == ("", False)
    assert calls == ["GET"] * 3


def test_automatic_refresh_stops_near_the_limit(monkeypatch):
    registers._reads.clear()
    monkeypatch.setattr(sheetlink, "lock", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read Google")))
    registers._reads.extend([registers.time.monotonic()] * sheetlink.AUTO_READS)
    sheetlink.refresh_if_stale(None, None)          # returns without touching the database or Google
    registers._reads.clear()


def test_tab_colour_is_read():
    answer = {"properties": {"title": "B"}, "sheets": [{"properties": {"title": "A", "tabColorStyle": {"rgbColor": {"red": 1, "blue": 0.2}}}, "data": [{}]}]}
    assert _client(answer, []).read()[1][0]["color"] == "#ff0033"


def test_formula_text_and_errors_are_read():
    answer = {"properties": {"title": "B"}, "sheets": [{"properties": {"title": "A"}, "data": [{"rowData": [{"values": [
        {"formattedValue": "#REF!", "userEnteredValue": {"formulaValue": "=Z9"}, "effectiveValue": {"errorValue": {"message": "No such cell"}}}]}]}]}]}
    tab = _client(answer, []).read()[1][0]
    assert tab["formulas"] == [[0, 0, "=Z9"]] and tab["errors"] == [[0, 0, "No such cell"]]
