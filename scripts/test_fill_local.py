"""直接调用 fill_excel 冒烟测试（部署到 ECS 后: python3 scripts/test_fill_local.py）。"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.excel_filler import fill_excel


def ensure_input():
    path = os.path.join(ROOT, "_test_input.xlsx")
    if os.path.isfile(path):
        return path
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.cell(1, 1, "Seller SKU")
    ws.cell(1, 2, "仓库SKU")
    ws.cell(2, 1, "TEST-MSKU-1")
    ws.cell(2, 2, "TEST-SKU-1")
    wb.save(path)
    return path


async def run():
    path = ensure_input()
    out = await fill_excel(path)
    print("OK", out, "size", os.path.getsize(out))


if __name__ == "__main__":
    try:
        asyncio.get_event_loop().run_until_complete(run())
    except Exception as e:
        print("FAIL", e)
        raise SystemExit(1)
