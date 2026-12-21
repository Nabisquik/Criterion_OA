from __future__ import annotations

import csv
import datetime as dt
import io
import sys

import requests
from playwright.sync_api import sync_playwright

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
ROWS = 10  # table rows to print per site

# AlaTenn page is the link in docs/assignment/Data_Engineer_take-home_exercise.pdf.
# Its grid is empty in the HTML; the page's script fills it from GetOpAvailPostings
# (transport.read in the page's kendoGrid config), sending the GetFilters() fields
# from the OpAvailPosting script bundle. Empty filters = all postings, newest first.
ALATENN_PAGE = "https://web-prd.myquorumcloud.com/BBTPA1IPWS/OpAvailPosting?tspno=3"
ALATENN_DATA = (
    "https://web-prd.myquorumcloud.com/BBTPA1IPWS/OpAvailPosting/GetOpAvailPostings?tspno=3"
)
ALATENN_COLS = [
    "GasDay",
    "CycleDescr",
    "LocId",
    "LocNm",
    "LocQtyTypeCode",
    "OprCapQty",
    "TotalSchdQty",
    "OprAvailCapQty",
]

TALLGRASS = "https://pipeline.tallgrassenergylp.com/Pages/Point.aspx?pipeline=302&type=OA"
TALLGRASS_COLS = [
    "GAS_DAY",
    "CYCLE_NAME",
    "LOC_ID",
    "LOC_NM",
    "OP_CAP_QTY",
    "SCHD_QTY",
    "OPER_AVAIL_CAP_QTY",
]
# Download form fields (from probe2.py): yesterday's gas day, Timely, delivery points.
TALLGRASS_FIELDS = {
    "ctl00$mainContent$tbGasFlow": (dt.date.today() - dt.timedelta(days=1)).strftime("%m/%d/%Y"),
    "ctl00$mainContent$tbgasflowend": "",
    "ctl00$mainContent$ddlCycle": "1",
    "ctl00$mainContent$location": "rbDelivery",
    "ctl00$mainContent$tbsegment": "",
    "ctl00$mainContent$tbpoint": "",
    "ctl00$mainContent$tbDRN": "",
    "ctl00$mainContent$btnDownload": "Download",
}
# Runs inside the loaded page, so the POST uses the browser's cookies and connection.
JS_POST = """
async ({url, fields}) => {
  const fd = new URLSearchParams();
  for (const e of document.querySelectorAll('form input[type=hidden]')) fd.set(e.name, e.value);
  for (const [k, v] of Object.entries(fields)) fd.set(k, v);
  const r = await fetch(url, {method: 'POST', body: fd});
  return {status: r.status, type: r.headers.get('content-type'), text: await r.text()};
}
"""


def header(label: str, status: int, content_type: str | None, size: int) -> None:
    print(f"\n=== {label} ===")
    print(f"status  {status}   type  {content_type}   bytes  {size}")


def table(rows: list[dict], cols: list[str], total: int | str) -> None:
    rows = [{c: str(r.get(c) or "")[:32] for c in cols} for r in rows[:ROWS]]
    widths = {c: max([len(c)] + [len(r[c]) for r in rows]) for c in cols}
    print(f"rows    {total} (showing {len(rows)})")
    print("  " + "  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        print("  " + "  ".join(r[c].ljust(widths[c]) for c in cols))


def alatenn() -> None:
    label = "AlaTenn via requests"
    try:
        s = requests.Session()
        s.headers["User-Agent"] = UA
        s.get(ALATENN_PAGE, timeout=30).raise_for_status()
        grid = {"sort": "", "page": 1, "pageSize": ROWS, "group": "", "filter": ""}
        filters = {"CycleId": "", "GasDay": "", "LocId": "", "LocPurpCode": ""}
        r = s.post(
            ALATENN_DATA,
            data={**grid, **filters},
            headers={"X-Requested-With": "XMLHttpRequest"},
            timeout=60,
        )
        header(label, r.status_code, r.headers.get("content-type"), len(r.content))
        data = r.json()
        table(data["Data"], ALATENN_COLS, data["Total"])
    except (requests.RequestException, ValueError, KeyError) as e:
        print(f"\n=== {label} ===\nERROR   {e!r}")


def tallgrass_requests() -> None:
    label = "Tallgrass via requests"
    try:
        r = requests.get(TALLGRASS, headers={"User-Agent": UA}, timeout=30)
        header(label, r.status_code, r.headers.get("content-type"), len(r.content))
        blocked = "_Incapsula_Resource" in r.text and "btnDownload" not in r.text
        print(
            "verdict BLOCKED (Incapsula JavaScript challenge)" if blocked else "verdict not blocked"
        )
        for line in r.text[:600].splitlines():
            print("  | " + line)
    except requests.RequestException as e:
        print(f"\n=== {label} ===\nERROR   {e!r}")


def tallgrass_playwright() -> None:
    label = "Tallgrass via playwright (Download)"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(locale="en-US", timezone_id="America/Chicago")
                # The first response is the challenge; its script reloads into the real
                # page. Wait for the Download button, reloading once if it never shows.
                for attempt in (1, 2):
                    page.goto(TALLGRASS, wait_until="domcontentloaded", timeout=60_000)
                    try:
                        page.wait_for_selector("#mainContent_btnDownload", timeout=20_000)
                        break
                    except Exception as e:
                        print(f"form not shown on attempt {attempt}: {e!r}")
                else:
                    print(f"\n=== {label} ===\nBLOCKED  form never appeared")
                    return
                res = page.evaluate(JS_POST, {"url": TALLGRASS, "fields": TALLGRASS_FIELDS})
            finally:
                browser.close()
        header(label, res["status"], res["type"], len(res["text"]))
        rows = list(csv.DictReader(io.StringIO(res["text"]), delimiter="\t"))
        table(rows, TALLGRASS_COLS, len(rows))
    except Exception as e:  # report any launch/navigation failure, never hide it
        print(f"\n=== {label} ===\nERROR   {e!r}")


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)  # print as it goes under Git Bash
    alatenn()
    tallgrass_requests()
    tallgrass_playwright()


if __name__ == "__main__":
    main()
