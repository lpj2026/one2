"""生成最小测试补货表（1 行 MSKU）。"""
import os
import sys

from openpyxl import Workbook

out = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_test_input.xlsx")
wb = Workbook()
ws = wb.active
ws.title = "Sheet1"
headers = [
    "Seller SKU",
    "仓库SKU",
    "备注",
    "",
    "90天退款率",
    "分类",
    "已采购",
    "国内仓",
    "待出库",
]
for i, h in enumerate(headers, 1):
    ws.cell(1, i, h)
ws.cell(2, 1, "TEST-MSKU-PLACEHOLDER")
ws.cell(2, 2, "TEST-SKU-PLACEHOLDER")
wb.save(out)
print(out)
