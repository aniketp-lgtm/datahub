import io

from openpyxl import Workbook, load_workbook

H = {"X-DataHub": "1"}
HEAD = ["Name", "Company", "Email", "City"]
ASHA = ["Asha Rao", "Nimbus", "asha@example.com", "Pune"]
VIK = ["Vikram Sen", "Peak", "vikram@example.com", "Delhi"]
MEERA = ["Meera Iyer", "Orbit", "meera@example.com", "Goa"]
JOHN = ["John D", "Cedar", "john@example.com", "Kochi"]


def csv(*rows):
    return ("\n".join(",".join(r) for r in (HEAD, *rows)) + "\n").encode()


def findings(client, kind):
    return [d for d in client.get("/api/duplicates").json() if d["kind"] == kind]


def content(client, fid):
    return client.get(client.get(f"/api/files/{fid}/download").json()["url"]).content


def remove(client, d, side="file", keep=(), version=1):
    return client.post(f"/api/duplicates/{d['id']}/remove-rows", json={"side": side, "version": version, "keep": list(keep)}, headers=H)


def test_repeated_rows_are_shown_and_only_the_repeats_are_removed_as_a_new_version(w):
    fid = w.upload(w.emp, name="a.csv", content=csv(ASHA, VIK, ASHA, MEERA, MEERA, JOHN)).json()["id"]
    d = findings(w.pm, "repeated_rows")[0]
    side = w.pm.get(f"/api/duplicates/{d['id']}").json()["sides"][0]
    assert [(r["no"], r["mark"]) for r in side["tabs"][0]["rows"]] == [(2, "keep"), (3, ""), (4, "dup"), (5, "keep"), (6, "dup"), (7, "")]
    assert side["why_not"] == "" and side["tabs"][0]["removable"] == 2
    r = remove(w.pm, d, keep=[["Sheet", 6], ["Sheet", 3]])  # one repeat unticked; row 3 was never flagged
    assert r.status_code == 200 and r.json()["removed"] == 1
    assert content(w.admin, fid) == csv(ASHA, VIK, MEERA, MEERA, JOHN)
    assert [v["version_no"] for v in w.pm.get(f"/api/files/{fid}").json()["versions"]] == [2, 1]
    # undo: the earlier version comes back as a third one
    assert w.pm.post(f"/api/files/{fid}/versions/1/restore", headers=H).status_code == 200
    assert content(w.admin, fid) == csv(ASHA, VIK, ASHA, MEERA, MEERA, JOHN)


def test_rows_shared_by_two_files_can_be_removed_from_either(w):
    first = w.upload(w.emp, name="march.csv", content=csv(ASHA, VIK, MEERA)).json()["id"]
    second = w.upload(w.emp, name="april.csv", content=csv(JOHN, ASHA, VIK)).json()["id"]
    d = findings(w.pm, "row_overlap")[0]
    sides = w.pm.get(f"/api/duplicates/{d['id']}").json()["sides"]
    assert [[r["no"] for r in s["tabs"][0]["rows"] if r["mark"] == "same"] for s in sides] == [[3, 4], [2, 3]]
    assert remove(w.pm, d, side="other").status_code == 200
    assert content(w.admin, first) == csv(MEERA)
    assert content(w.admin, second) == csv(JOHN, ASHA, VIK)


def test_differing_records_are_paired_with_the_differences_marked(w):
    w.upload(w.emp, name="march.csv", content=csv(ASHA, VIK))
    changed = ["Vikram Sen", "Peak", "vikram@example.com", "Mumbai"]
    second = w.upload(w.emp, name="april.csv", content=csv(JOHN, changed)).json()["id"]
    d = findings(w.pm, "row_conflict")[0]
    body = w.pm.get(f"/api/duplicates/{d['id']}").json()
    assert body["pair_count"] == 1 and body["pairs"][0]["diff"] == [3]
    assert remove(w.pm, d, side="file").status_code == 200
    assert content(w.admin, second) == csv(JOHN)


def test_who_may_look_and_remove_and_stale_views_are_refused(w):
    w.upload(w.emp, name="a.csv", content=csv(ASHA, ASHA, VIK))
    d = findings(w.pm, "repeated_rows")[0]
    assert w.outsider.get(f"/api/duplicates/{d['id']}").status_code == 404
    assert w.emp2.get(f"/api/duplicates/{d['id']}").status_code == 403
    assert remove(w.emp2, d).status_code == 403
    assert remove(w.pm, d, version=2).status_code == 409
    assert remove(w.pm, d, keep=[["Sheet", 3]]).status_code == 422
    assert remove(w.emp, d).status_code == 200  # the uploader may
    assert remove(w.emp, d, version=2).status_code in (404, 409)  # already decided


def test_excel_rows_are_removed_with_links_and_merged_blocks_moving_up(w):
    wb = Workbook()
    ws = wb.active
    ws.title = "Contacts"
    for row in (HEAD, ASHA, ASHA, VIK, MEERA):
        ws.append(row)
    ws["E5"] = "LinkedIn"
    ws["E5"].hyperlink = "https://www.linkedin.com/in/meera"
    ws.merge_cells("F4:F5")
    ws["G1"] = "=1+1"
    buf = io.BytesIO()
    wb.save(buf)
    fid = w.upload(w.emp, name="c.xlsx", content=buf.getvalue()).json()["id"]
    d = findings(w.pm, "repeated_rows")[0]
    assert "formulas" in w.pm.get(f"/api/duplicates/{d['id']}").json()["sides"][0]["warning"]
    assert remove(w.pm, d).status_code == 200
    out = load_workbook(io.BytesIO(content(w.admin, fid)))["Contacts"]
    assert [out.cell(r, 1).value for r in range(1, 5)] == ["Name", "Asha Rao", "Vikram Sen", "Meera Iyer"]
    assert out["E4"].hyperlink.target == "https://www.linkedin.com/in/meera"
    assert [str(m) for m in out.merged_cells.ranges] == ["F3:F4"]
