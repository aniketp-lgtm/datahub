import io


def _workbook(tabs):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tabs:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _real_like():
    firms = [f"Firm {i}" for i in range(1, 11)]
    return [
        ("Index", [["Tab", "What it is"]] + [[t, "see this tab"] for t in ["Index", "Model Build", "Outreach", "Meetings"]]),
        ("Model Build Logic", [["Logic"], ["x" * 200], ["y" * 200], ["z" * 200], ["w" * 200], ["v" * 200]]),
        ("Model Build", [[None, None, "Primary", None, None, "Secondary", None],
                         ["Company Name", "Linkedin Url", "Industry", "City", "Revenue", "Expansion Signals", "Intent score"]]
         + [[f, f"https://linkedin.com/company/{f.replace(' ', '-').lower()}", ["IT", "Food"][i % 2], "Pune", i * 10, f"signal {i}", i]
            for i, f in enumerate(firms)]),
        ("Outreach", [["Company Name", "Contacted on", "Owner", "Status"]]
         + [[f, f"2026-01-{i + 1:02d}", "Asha", ["sent", "replied"][i % 2]] for i, f in enumerate(firms[:8])]),
        ("Meetings", [["Account", "Meeting date", "Outcome"]] + [[f, f"2026-02-{i + 1:02d}", "good"] for i, f in enumerate(firms[:5])]),
    ]
