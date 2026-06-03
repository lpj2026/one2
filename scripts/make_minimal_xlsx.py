"""生成仅含 Seller SKU + 仓库SKU 两列的测试表。"""
import os
from openpyxl import Workbook

out = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_test_minimal.xlsx")
wb = Workbook()
ws = wb.active
ws.title = "Sheet1"
ws.cell(1, 1, "Seller SKU")
ws.cell(1, 2, "仓库SKU")
ws.cell(2, 1, "LZY-US-10028-0770")
ws.cell(2, 2, "LZY-US-10028-0770")
wb.save(out)
print(out)
