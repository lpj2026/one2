"""Excel 读取与填充逻辑。"""

import asyncio
import logging
import os
import re
from datetime import date, timedelta

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from .lingxing_client import (
    make_client,
    resolve_amazon_sids,
    resolve_target_wids,
    get_restock_suggestions,
    get_order_profit,
    get_inventory_details,
)

logger = logging.getLogger(__name__)
ERROR_MARKER = "#ERROR"
FORMULA_LEAD_DAYS = int(os.getenv("FORMULA_LEAD_DAYS", "30"))
# 模板 Q-X 列通常自带公式，中间列填好后由 Excel 重算；仅无公式的模板才需下面两项
FORMULA_IN_DATA_ROWS = os.getenv("FORMULA_IN_DATA_ROWS", "0").strip() in ("1", "true", "yes")
WRITE_QX_VALUES = os.getenv("WRITE_QX_VALUES", "0").strip() in ("1", "true", "yes")

# 列号默认值（未识别表头时）
DEFAULT_COLS = {
    "a_msku": 1,
    "b_sku": 2,
    "d_profit": 4,
    "e_refund": 5,
    "g_purchase": 7,
    "h_domestic": 8,
    "i_pending": 9,
    "j_sell": 10,
    "k_transit": 11,
    "l_total": 12,
    "m7": 13,
    "n14": 14,
    "o30": 15,
    "p60": 16,
    "q": 17,
    "r": 18,
    "s": 19,
    "t": 20,
    "u": 21,
    "v": 22,
    "w": 23,
    "x": 24,
}

HEADER_RULES = [
    ("a_msku", ("seller",), ()),
    ("b_sku", ("仓库",), ("seller",)),
    ("d_profit", ("利润率", "30"), ()),
    ("e_refund", ("退款",), ()),
    ("g_purchase", ("已采购", "待到货"), ()),
    ("h_domestic", ("国内仓",), ()),
    ("i_pending", ("待出库",), ()),
    ("j_sell", ("在售", "可售"), ()),
    ("k_transit", ("在途",), ()),
    ("l_total", ("总库存",), ()),
    ("p60", ("60", "销量"), ()),
    ("o30", ("30", "销量"), ()),
    ("n14", ("14", "销量"), ()),
    ("m7", ("7天",), ()),
    ("q", ("14天", "平均"), ()),
    ("r", ("30天", "平均"), ()),
    ("s", ("60天", "平均"), ()),
    ("t", ("安全库存",), ()),
    ("u", ("平均月", "销量"), ()),
    ("v", ("补货量",), ()),
    ("w", ("补货时间",), ()),
    ("x", ("发货量",), ()),
]


async def fill_excel(file_path):
    wb = load_workbook(file_path, data_only=False)
    wb_vals = load_workbook(file_path, data_only=True)
    ws = _get_sheet(wb)
    ws_vals = _get_sheet(wb_vals)
    cols = _detect_columns(ws)

    rows = _collect_rows(ws, ws_vals, cols)
    if not rows:
        raise ValueError("Sheet1 无有效数据（A 列 Seller SKU 为空）")

    msku_list = list({r["msku"] for r in rows})
    sku_list = list({r["sku"] for r in rows if r["sku"]})
    logger.info(
        "rows=%s msku=%s sku=%s cols[i]=%s",
        len(rows),
        len(msku_list),
        len(sku_list),
        cols["i_pending"],
    )

    today = date.today()
    d30 = (today - timedelta(days=30)).isoformat()
    d90 = (today - timedelta(days=90)).isoformat()
    today_str = today.isoformat()

    # 全程共用一个 HTTP 客户端，且内部 API 全部串行，避免 py36+httpx0.22 在 gather+aclose 时关闭连接池
    client = make_client()
    try:
        sid_list = await resolve_amazon_sids(client)
        target_wids, wh_names = await resolve_target_wids(client)
        if sku_list and not target_wids:
            logger.warning("未匹配仓库 wid，G/H/I 将为 0")

        restock_items = await get_restock_suggestions(client, sid_list, msku_list)
        profit30_items = await get_order_profit(
            client, sid_list, msku_list, d30, today_str
        )
        profit90_items = await get_order_profit(
            client, sid_list, msku_list, d90, today_str
        )
        inventory_items = await get_inventory_details(
            client, sku_list, target_wids
        )
    finally:
        await client.aclose()

    restock_map = _index_restock(restock_items)
    profit30_map = _index_profit(profit30_items)
    profit90_map = _index_profit_refund(profit90_items)
    inventory_map = _index_inventory(inventory_items)

    errors = 0
    for row in rows:
        rn = row["row"]
        msku, sku = row["msku"], row["sku"]
        r = restock_map.get(msku)
        p30 = profit30_map.get(msku)
        p90 = profit90_map.get(msku)
        inv = _lookup_inventory(inventory_map, sku)

        _set_rate_cell(ws, rn, cols["d_profit"], p30)
        _set_rate_cell(ws, rn, cols["e_refund"], p90)
        _write_inventory(ws, rn, cols, inv)

        if r:
            j_val = r["j"]
            l_val = r["l"]
            _set_number(ws, rn, cols["j_sell"], j_val)
            _set_number(ws, rn, cols["k_transit"], l_val - j_val)
            _set_number(ws, rn, cols["l_total"], l_val)
            _set_number(ws, rn, cols["m7"], r["m"])
            _set_number(ws, rn, cols["n14"], r["n"])
            _set_number(ws, rn, cols["o30"], r["o"])
            _set_number(ws, rn, cols["p60"], r["p"])
        else:
            for key in ("j_sell", "k_transit", "l_total", "m7", "n14", "o30", "p60"):
                _set_text(ws, rn, cols[key], ERROR_MARKER)

        if not r or p30 is None or p90 is None:
            errors += 1

        if FORMULA_IN_DATA_ROWS:
            for col, formula in _builtin_formulas(rn, cols).items():
                _resolve_cell(ws, rn, col).value = formula
        elif WRITE_QX_VALUES:
            _apply_row_values(ws, rn, cols)

    if FORMULA_IN_DATA_ROWS or WRITE_QX_VALUES:
        _write_formula_template_row(ws, cols)
    else:
        _ensure_qx_formulas(ws, rows, cols)

    if wb.calculation is not None:
        wb.calculation.fullCalcOnLoad = True
        wb.calculation.calcMode = "auto"

    wb_vals.close()
    output_path = _make_output_path(file_path)
    wb.save(output_path)
    logger.info("saved %s rows=%s errors=%s wh=%s", output_path, len(rows), errors, wh_names)
    return output_path


def _make_output_path(file_path):
    base, ext = os.path.splitext(file_path)
    if base.endswith("_filled"):
        base = base[: -len("_filled")]
    return base + "_filled" + ext


def _get_sheet(wb):
    if "Sheet1" in wb.sheetnames:
        return wb["Sheet1"]
    return wb.worksheets[0]


def _norm_header(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def _detect_columns(ws):
    cols = dict(DEFAULT_COLS)
    found = set()
    for col in range(1, min(ws.max_column, 40) + 1):
        raw = ws.cell(row=1, column=col).value
        if raw is None:
            continue
        h = _norm_header(raw)
        if not h:
            continue
        for key, must, avoid in HEADER_RULES:
            if key in found:
                continue
            if any(a in h for a in avoid):
                continue
            if all(m in h for m in must):
                cols[key] = col
                found.add(key)
                break
    logger.info("column map: %s", {k: cols[k] for k in sorted(cols) if k in DEFAULT_COLS})
    return cols


def _cell_value(ws, row, col):
    val = ws.cell(row=row, column=col).value
    if val is None:
        return ""
    if isinstance(val, float) and val == int(val):
        return str(int(val))
    return str(val).strip()


def _collect_rows(ws, ws_vals, cols):
    rows = []
    max_row = max(ws.max_row or 2, ws_vals.max_row or 2)
    col_a, col_b = cols["a_msku"], cols["b_sku"]

    for rn in range(2, max_row + 1):
        a = _cell_value(ws_vals, rn, col_a)
        if not a or a.startswith("=") or a.lower() == "none":
            a = _cell_value(ws, rn, col_a)
        if not a or a.startswith("="):
            continue
        b = _cell_value(ws_vals, rn, col_b)
        if b.startswith("="):
            b = _cell_value(ws, rn, col_b)
        rows.append({"row": rn, "msku": a, "sku": b})
    return rows


def _resolve_cell(ws, row, col):
    cell = ws.cell(row=row, column=col)
    if isinstance(cell, MergedCell):
        for rng in ws.merged_cells.ranges:
            if cell.coordinate in rng:
                return ws.cell(row=rng.min_row, column=rng.min_col)
    return cell


def _set_number(ws, row, col, value):
    cell = _resolve_cell(ws, row, col)
    cell.value = value
    cell.number_format = "0"


def _set_text(ws, row, col, value):
    cell = _resolve_cell(ws, row, col)
    cell.value = value


def _set_rate_cell(ws, row, col, rate):
    cell = _resolve_cell(ws, row, col)
    if rate is None:
        cell.value = ERROR_MARKER
        cell.number_format = "General"
    else:
        cell.value = rate
        cell.number_format = "0.00%"


def _write_inventory(ws, row, cols, inv):
    if inv:
        g, h, i = inv
    else:
        g, h, i = 0, 0, 0
    _set_number(ws, row, cols["g_purchase"], g)
    _set_number(ws, row, cols["h_domestic"], h)
    _set_number(ws, row, cols["i_pending"], i)


def _col_letter(col):
    return get_column_letter(col)


def _builtin_formulas(row, cols):
    r = row
    c = cols
    d = FORMULA_LEAD_DAYS
    N, O, P = _col_letter(c["n14"]), _col_letter(c["o30"]), _col_letter(c["p60"])
    R, U, H, G, T, L, I, J, V = (
        _col_letter(c["r"]),
        _col_letter(c["u"]),
        _col_letter(c["h_domestic"]),
        _col_letter(c["g_purchase"]),
        _col_letter(c["t"]),
        _col_letter(c["l_total"]),
        _col_letter(c["i_pending"]),
        _col_letter(c["j_sell"]),
        _col_letter(c["v"]),
    )
    Q, S = _col_letter(c["q"]), _col_letter(c["s"])
    return {
        c["q"]: "=IFERROR({}{}/14,0)".format(N, r),
        c["r"]: "=IFERROR({}{}/30,0)".format(O, r),
        c["s"]: "=IFERROR({}{}/60,0)".format(P, r),
        c["t"]: "={}{}*{}".format(R, r, d),
        c["u"]: "={}{}".format(O, r),
        c["v"]: "={}{}-{}{}-{}{}+({}{}-{}{})-{}{}".format(
            U, r, H, r, G, r, T, r, L, r, I, r
        ),
        c["w"]: '=IF({}{}>0,({}{}-{}{})/{}{},"")'.format(R, r, J, r, V, r, R, r),
        c["x"]: "={}{}-{}{}".format(T, r, L, r),
    }


def _ensure_qx_formulas(ws, rows, cols, template_row=2):
    """保留模板 Q-X 公式；缺失时从第 2 行模板按行号平移复制（兼容 WPS 打开）。"""
    qx_keys = ("q", "r", "s", "t", "u", "v", "w", "x")
    templates = {}
    for key in qx_keys:
        col = cols[key]
        tv = _resolve_cell(ws, template_row, col).value
        if isinstance(tv, str) and tv.startswith("="):
            templates[key] = (col, tv, get_column_letter(col) + str(template_row))

    for row in rows:
        rn = row["row"]
        row_delta = rn - template_row
        for key in qx_keys:
            col = cols[key]
            cell = _resolve_cell(ws, rn, col)
            cur = cell.value
            if isinstance(cur, str) and cur.startswith("="):
                cell.value = cur
                continue
            tpl = templates.get(key)
            if not tpl:
                continue
            _, tformula, origin = tpl
            if row_delta == 0:
                cell.value = tformula
            else:
                cell.value = Translator(
                    tformula, origin=origin
                ).translate_formula(row_delta=row_delta, col_delta=0)


def _write_formula_template_row(ws, cols, template_row=2):
    """在第 2 行写入 Q-X 公式模板（仅本 Sheet 引用，无外部链接）。"""
    for col, formula in _builtin_formulas(template_row, cols).items():
        cell = _resolve_cell(ws, template_row, col)
        cell.value = formula


def _num_at(ws, row, col):
    v = _resolve_cell(ws, row, col).value
    if v is None or v == "" or v == ERROR_MARKER:
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _calc_derived(ws, row, cols):
    n = _num_at(ws, row, cols["n14"])
    o = _num_at(ws, row, cols["o30"])
    p = _num_at(ws, row, cols["p60"])
    q = n / 14 if n else 0
    r = o / 30 if o else 0
    s = p / 60 if p else 0
    t = r * FORMULA_LEAD_DAYS
    u = o
    h = _num_at(ws, row, cols["h_domestic"])
    g = _num_at(ws, row, cols["g_purchase"])
    i = _num_at(ws, row, cols["i_pending"])
    l_ = _num_at(ws, row, cols["l_total"])
    j = _num_at(ws, row, cols["j_sell"])
    v = u - h - g + (t - l_) - i
    w = (j - v) / r if r > 0 else None
    x = t - l_
    return {
        cols["q"]: round(q, 4),
        cols["r"]: round(r, 4),
        cols["s"]: round(s, 4),
        cols["t"]: round(t, 2),
        cols["u"]: round(u, 2),
        cols["v"]: round(v, 2),
        cols["w"]: round(w, 4) if w is not None else None,
        cols["x"]: round(x, 2),
    }


def _apply_row_values(ws, row, cols):
    """按公式逻辑算出 Q-X 数值并写入（避免外部链接公式在 WPS 显示空白）。"""
    for col, val in _calc_derived(ws, row, cols).items():
        cell = _resolve_cell(ws, row, col)
        if val is None:
            cell.value = None
        else:
            cell.value = val
            cell.number_format = "0.####"


def _sku_key(sku):
    return (sku or "").strip().upper()


def _lookup_inventory(inventory_map, sku):
    if not sku:
        return None
    return inventory_map.get(_sku_key(sku))


def _to_num(v):
    if v is None or v == "":
        return 0
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def _to_rate(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _lock_qty(item):
    lock = _to_num(item.get("product_lock_num"))
    third = item.get("third_inventory")
    if isinstance(third, dict):
        lock += _to_num(third.get("qty_reserved"))
    elif isinstance(third, list):
        for t in third:
            if isinstance(t, dict):
                lock += _to_num(t.get("qty_reserved"))
    return lock


def _index_restock(items):
    result = {}
    for item in items:
        basic = item.get("basic_info", {})
        msku = ""
        mfn_list = basic.get("msku_fnsku_list", [])
        if mfn_list:
            msku = mfn_list[0].get("msku", "")
        if not msku:
            continue

        aq = item.get("amazon_quantity_info", {})
        sc = item.get("scm_quantity_info", {})
        si = item.get("sales_info", {})

        total_stock = (
            _to_num(aq.get("amazon_quantity_valid"))
            + _to_num(aq.get("amazon_quantity_shipping"))
            + _to_num(sc.get("sc_quantity_local_valid"))
            + _to_num(sc.get("sc_quantity_local_qc"))
            + _to_num(sc.get("sc_quantity_purchase_shipping"))
            + _to_num(sc.get("sc_quantity_local_shipping"))
            + _to_num(sc.get("sc_quantity_purchase_plan"))
            + _to_num(sc.get("sc_quantity_oversea_valid"))
            + _to_num(sc.get("sc_quantity_oversea_shipping"))
        )

        result[msku] = {
            "j": _to_num(aq.get("afn_fulfillable_quantity")),
            "l": total_stock,
            "m": _to_num(si.get("sales_total_7")),
            "n": _to_num(si.get("sales_total_14")),
            "o": _to_num(si.get("sales_total_30")),
            "p": _to_num(si.get("sales_total_60")),
        }
    return result


def _index_profit(items):
    result = {}
    for item in items:
        pl = item.get("price_list", [])
        msku = pl[0].get("seller_sku", "") if pl else ""
        if not msku:
            continue
        rate = _to_rate(item.get("gross_margin"))
        if msku in result:
            result[msku] = (result[msku] + rate) / 2
        else:
            result[msku] = rate
    return result


def _index_profit_refund(items):
    result = {}
    for item in items:
        pl = item.get("price_list", [])
        msku = pl[0].get("seller_sku", "") if pl else ""
        if not msku:
            continue
        rate = _to_rate(item.get("refund_amount_rate"))
        if msku in result:
            result[msku] = (result[msku] + rate) / 2
        else:
            result[msku] = rate
    return result


def _index_inventory(items):
    result = {}
    for item in items:
        sku = _sku_key(item.get("sku"))
        if not sku:
            continue
        onway = _to_num(item.get("quantity_receive"))
        valid = _to_num(item.get("product_valid_num"))
        lock = _lock_qty(item)
        if sku in result:
            p = result[sku]
            result[sku] = (p[0] + onway, p[1] + valid, p[2] + lock)
        else:
            result[sku] = (onway, valid, lock)
    return result
