"""多 SKU 填充冒烟（模拟真实补货表行数，验证连接池不会提前关闭）。"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from openpyxl import Workbook
from services.excel_filler import fill_excel


def make_multi_input(n=12):
    path = os.path.join(ROOT, "_test_multi.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.cell(1, 1, "Seller SKU")
    ws.cell(1, 2, "仓库SKU")
    for i in range(n):
        ws.cell(2 + i, 1, "MSKU-TEST-{:03d}".format(i + 1))
        ws.cell(2 + i, 2, "SKU-TEST-{:03d}".format(i + 1))
    wb.save(path)
    return path


async def run():
    path = make_multi_input(12)
    print("input", path)
    out = await fill_excel(path)
    print("OK", out, "size", os.path.getsize(out))


if __name__ == "__main__":
    try:
        asyncio.get_event_loop().run_until_complete(run())
    except Exception as e:
        print("FAIL", e)
        raise SystemExit(1)
