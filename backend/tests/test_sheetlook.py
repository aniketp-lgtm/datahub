from app import sheetlook
from tests.test_sheets import change, google, layout, link  # noqa: F401  (the stand-in for Google)


def test_looks_are_read_once_per_style():
    bold = {"effectiveFormat": {"textFormat": {"bold": True, "fontFamily": "Arial", "fontSize": 10},
                                "backgroundColor": {"red": 1, "green": 1, "blue": 1}}}
    sheet = {"properties": {"gridProperties": {"frozenRowCount": 1}}, "merges": [{"endRowIndex": 1, "endColumnIndex": 2}],
             "conditionalFormats": [{}], "data": [{"rowData": [{"values": [bold, bold, {
                 "dataValidation": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": "a"}]}}}]}],
                 "columnMetadata": [{"pixelSize": 100}, {"pixelSize": 160}]}]}
    assert sheetlook.look(sheet) == {"styles": [{"b": 1}], "cells": [[0, 0, 0], [0, 1, 0]], "lists": [[0, 2, ["a"]]],
                                     "widths": {"1": 160}, "merges": [[0, 0, 0, 1]], "frozen": [1, 0], "highlights": 1}
    assert sheetlook.look({"data": [{}]}) == {}


def test_formatting_goes_to_google_and_cannot_lose_values(w, google):
    from tests.test_sheets import FakeGoogle
    fid = link(w).json()["id"]
    do = lambda op, **body: layout(w.admin, fid, op, **body)
    assert do("format", index=0, col=0, width=3, bold=True, background="#ff0000").status_code == 200
    kind, sent = FakeGoogle.calls[-1]
    assert kind == "repeatCell" and sent["fields"] == "userEnteredFormat.textFormat.bold,userEnteredFormat.backgroundColorStyle"
    for op, extra in (("borders", {}), ("sort", {"index": 1, "count": 2, "width": 4}), ("checkbox", {}), ("freeze", {}),
                      ("dropdown", {"values": ["Yes", "No"]}), ("highlight", {"name": "contains", "values": ["a"], "background": "#00ff00"})):
        assert do(op, **extra).status_code == 200, op
    assert do("merge", index=1, col=0, width=2).status_code == 409        # would drop a value
    assert do("split", index=1, col=0).status_code == 409                 # would write over filled cells
    assert do("highlight", name="equals", values=["=IMPORTDATA(A1)"], background="#00ff00").status_code == 400
    assert do("format").status_code == 400
    assert layout(w.emp2, fid, "format", bold=True).status_code == 403
