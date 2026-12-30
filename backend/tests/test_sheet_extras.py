from app import sheettrack
from tests.test_sheets import change, google, layout, link  # noqa: F401  (the stand-in for Google)


def test_rows_and_columns_keep_their_comments():
    move = lambda op, i, index, count=1, to=0: sheettrack.moved_to(op, i, index, count, to)
    assert [move("insert_rows", i, 2, 2) for i in (1, 2, 3)] == [1, 4, 5]
    assert [move("delete_rows", i, 1, 2) for i in (0, 1, 2, 3)] == [0, None, None, 1]
    order = list("abcdef")                                  # move "bc" before "f", then "de" before "b"
    assert "".join(sorted(order, key=lambda x: move("move_rows", order.index(x), 1, 2, 5))) == "adebcf"
    assert "".join(sorted(order, key=lambda x: move("move_rows", order.index(x), 3, 2, 1))) == "adebcf"


def test_comments_history_and_presence(w, google):
    fid = link(w).json()["id"]
    url = f"/api/files/{fid}/sheet"
    assert w.emp2.post(f"{url}/comments", json={"tab": "People", "row": 1, "col": 0, "text": "check"}).status_code == 201
    assert w.outsider.get(f"{url}/comments").status_code == 404
    assert w.outsider.post(f"{url}/here", json={}).status_code == 404
    assert change(w.emp, fid, [(1, 0, "Ada Lovelace", "Ada L")]).status_code == 200
    was = w.emp2.get(f"{url}/history", params={"tab": "People", "row": 1, "col": 0}).json()
    assert [(h["old"], h["new"]) for h in was] == [("Ada Lovelace", "Ada L")]
    assert layout(w.admin, fid, "insert_rows", index=1).status_code == 200
    [note] = w.emp2.get(f"{url}/comments").json()
    assert note["row"] == 2 and note["value"] == "Ada Lovelace" and note["can_resolve"]
    assert w.emp2.get(f"{url}/history", params={"tab": "People", "row": 2, "col": 0}).json()
    w.emp.post(f"{url}/here", json={"tab": "People", "cell": "B2"})
    seen = w.emp2.post(f"{url}/here", json={"tab": "People", "cell": "A1"}).json()
    assert seen["people"][0]["cell"] == "B2" and seen["comments"][0]["count"] == 1
    assert w.emp2.post(f"{url}/comments/{note['id']}/resolve").status_code == 200
    assert w.emp2.post(f"{url}/here", json={}).json()["comments"] == []


def test_versions_restore_and_who_may(w, google):
    fid = link(w).json()["id"]
    url = f"/api/files/{fid}/sheet"
    before = [list(r) for r in google["tabs"]["People"]]
    change(w.emp, fid, [(1, 0, "Ada Lovelace", "Zed")])
    change(w.emp, fid, [(1, 0, "Zed", "Zee")])          # within ten minutes: no second version
    [v] = w.emp2.get(f"{url}/versions").json()
    assert w.emp2.post(f"{url}/versions/{v['id']}/restore", json={"tab": "People"}).status_code == 403
    assert w.emp.post(f"{url}/versions/{v['id']}/restore", json={"tab": "People"}).status_code == 200
    assert google["tabs"]["People"] == before
    assert len(w.emp.get(f"{url}/versions").json()) == 2           # the restore can itself be undone


def test_saved_charts(w, google):
    fid = link(w).json()["id"]
    url = f"/api/files/{fid}/sheet/views"
    body = {"title": "By city", "tab": "People", "kind": "column", "group": 3, "value": 0, "agg": "count"}
    assert w.emp.post(url, json=body).status_code == 201
    [view] = w.emp2.get(url).json()
    assert view["group"] == 3 and not view["can_delete"]
    assert w.emp2.delete(f"{url}/{view['id']}").status_code == 403
    assert layout(w.admin, fid, "insert_cols", index=0).status_code == 200
    assert w.emp2.get(url).json()[0]["group"] == 4
    assert w.emp.delete(f"{url}/{view['id']}").status_code == 200


def test_the_phone_editor_leaves_the_same_trail(w, google):
    from tests.test_sheets import edit
    fid = link(w).json()["id"]
    assert edit(w.emp, fid, 1, 0, "Ada Lovelace", "Ada K").status_code == 200
    url = f"/api/files/{fid}/sheet"
    assert w.emp.get(f"{url}/history", params={"tab": "People", "row": 1, "col": 0}).json()[0]["new"] == "Ada K"
    assert len(w.emp.get(f"{url}/versions").json()) == 1
