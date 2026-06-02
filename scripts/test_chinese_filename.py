"""测试中文文件名下载头（模拟 补货表5.13 多店铺(1).xlsx）。"""
import os
import sys

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.getenv("TEST_BASE_URL", "http://8.137.177.25:8000")
xlsx = os.path.join(ROOT, "_test_input.xlsx")
if not os.path.isfile(xlsx):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.cell(1, 1, "Seller SKU")
    ws.cell(1, 2, "仓库SKU")
    ws.cell(2, 1, "MSKU-TEST-1")
    ws.cell(2, 2, "SKU-TEST-1")
    wb.save(xlsx)

chinese_name = "补货表5.13 多店铺(1).xlsx"

with open(xlsx, "rb") as f:
    r = httpx.post(
        BASE + "/api/fill",
        files={"file": (chinese_name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        timeout=300,
    )

if "json" in (r.headers.get("content-type") or ""):
    print("FAIL", r.text[:400])
    sys.exit(1)

cd = r.headers.get("content-disposition", "")
print("status", r.status_code)
print("Content-Disposition:", cd[:120])
if r.status_code != 200:
    print("FAIL body", r.text[:200])
    sys.exit(1)
if "filename" not in cd:
    print("FAIL missing disposition")
    sys.exit(1)
print("OK bytes", len(r.content))
