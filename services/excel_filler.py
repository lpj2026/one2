"""Excel 读取与填充逻辑。"""

import asyncio
import logging
import os
import re
from datetime import date, timedelta

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell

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

# 仅填充领星 API / 派生数据列；公式列（Q-X 等）一律不写入
LINGXING_FILL_KEYS = (
    "d_profit",
    "ad_rate",
    "e_refund",
    "g_purchase",
    "h_domestic",
    "i_pending",
    "j_fba_stock",
    "k_fba_transit",
    "l_total",
    "m7",
    "n14",
    "o30",
    "p60",
)

HEADER_RULES = [
    ("a_msku", ("seller",), ()),
    ("b_sku", ("仓库",), ("seller",)),
    ("ad_rate", ("广告", "费率"), ()),
    ("e_refund", ("90", "退款"), ()),
    ("g_purchase", ("已采购",), ("国内仓", "退款")),
    ("h_domestic", ("国内仓",), ()),
    ("i_pending", ("待出库",), ()),
    ("j_fba_stock", ("fba", "在库"), ("在途", "总库存")),
    ("j_fba_stock", ("在售", "可售"), ("在途", "总库存")),
    ("k_fba_transit", ("fba", "在途"), ("总库存", "在库")),
    ("k_fba_transit", ("在途",), ("总库存", "在库", "fba")),
    ("l_total", ("总库存",), ()),
    ("p60", ("60", "销量"), ()),
    ("o30", ("30", "销量"), ()),
    ("n14", ("14", "销量"), ()),
    ("m7", ("7天",), ()),
]

# 用户只上传 A/B 两列时，在右侧追加领星数据列（不含公式列）
APPEND_LINGXING_HEADERS = [
    ("d_profit", "近30天利润率"),
    ("ad_rate", "广告费率"),
    ("e_refund", "近90天退款率"),
    ("g_purchase", "已采购数量"),
    ("h_domestic", "国内仓数量"),
    ("i_pending", "待出库"),
    ("j_fba_stock", "FBA在库"),
    ("k_fba_transit", "FBA在途"),
    ("l_total", "总库存"),
    ("m7", "7天销量"),
    ("n14", "14天销量"),
    ("o30", "30天销量"),
    ("p60", "60天销量"),
]


async def fill_excel(file_path):
    try:
        wb = load_workbook(file_path, data_only=False)
        wb_vals = load_workbook(file_path, data_only=True)
    except Exception as e:
        raise ValueError(
            "无法读取 Excel 文件，请上传 .xlsx 格式且未损坏的工作簿: {}".format(e)
        ) from e

    ws = _get_sheet(wb)
    ws_vals = _get_sheet(wb_vals)
    cols, found = _detect_columns(ws)
    cols, found = _ensure_lingxing_columns(ws, cols, found)
    active = {k: cols[k] for k in LINGXING_FILL_KEYS if k in found}
    data_start = _find_first_data_row(ws, cols)

    rows = _collect_rows(ws, ws_vals, cols, data_start)
    if not rows:
        raise ValueError(
            "未找到有效 Seller SKU。请在 A 列（或表头为 Seller SKU 的列）从第 {} 行起填写 MSKU".format(
                data_start
            )
        )

    msku_list = list({r["msku"] for r in rows})
    sku_list = list({r["sku"] for r in rows if r["sku"]})
    logger.info(
        "rows=%s msku=%s sku=%s active_cols=%s",
        len(rows),
        len(msku_list),
        len(sku_list),
        sorted(active.keys()),
    )

    today = date.today()
    # 与领星「最近30/90天」一致：含今天共 N 天 → 起始日 = today-(N-1)
    d30 = (today - timedelta(days=29)).isoformat()
    d90 = (today - timedelta(days=89)).isoformat()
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
    profit30_map, ad_rate30_map = _index_order_profit_30d(profit30_items)
    profit90_map = _index_profit_refund(profit90_items)
    inventory_map = _index_inventory(inventory_items)

    errors = 0
    for row in rows:
        rn = row["row"]
        msku, sku = row["msku"], row["sku"]
        r = restock_map.get(msku)
        p30 = _profit_map_get(profit30_map, msku)
        p90 = _profit_map_get(profit90_map, msku)
        inv = _lookup_inventory(inventory_map, sku)

        if "d_profit" in active:
            _set_rate_cell(ws, rn, cols["d_profit"], p30)
        if "ad_rate" in active:
            _set_rate_cell(ws, rn, cols["ad_rate"], _profit_map_get(ad_rate30_map, msku))
        if "e_refund" in active:
            _set_rate_cell(ws, rn, cols["e_refund"], p90)
        _write_inventory(ws, rn, cols, active, inv)

        if r:
            j_val = r["j"]
            k_val = r["k"]
            l_val = r["l"]
            if "j_fba_stock" in active:
                _set_number(ws, rn, cols["j_fba_stock"], j_val)
            if "k_fba_transit" in active:
                _set_number(ws, rn, cols["k_fba_transit"], k_val)
            if "l_total" in active:
                _set_number(ws, rn, cols["l_total"], l_val)
            if "m7" in active:
                _set_number(ws, rn, cols["m7"], r["m"])
            if "n14" in active:
                _set_number(ws, rn, cols["n14"], r["n"])
            if "o30" in active:
                _set_number(ws, rn, cols["o30"], r["o"])
            if "p60" in active:
                _set_number(ws, rn, cols["p60"], r["p"])
        else:
            for key in (
                "j_fba_stock",
                "k_fba_transit",
                "l_total",
                "m7",
                "n14",
                "o30",
                "p60",
            ):
                if key in active:
                    _set_number(ws, rn, cols[key], 0)

        if not r or p30 is None or p90 is None:
            errors += 1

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
    """按第 1 行表头识别 A/B 与领星数据列；不识别公式列。"""
    cols = {}
    found = set()
    max_col = max(ws.max_column or 2, 2)
    scan_to = max(max_col, 40)

    for col in range(1, scan_to + 1):
        raw = ws.cell(row=1, column=col).value
        if raw is None:
            continue
        h = _norm_header(raw)
        if not h:
            continue
        if "d_profit" not in found and ("利润率" in h or "毛利" in h) and "退款" not in h:
            cols["d_profit"] = col
            found.add("d_profit")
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

    cols.setdefault("a_msku", 1)
    cols.setdefault("b_sku", 2)

    logger.info(
        "column map: a=%s b=%s lingxing=%s",
        cols["a_msku"],
        cols["b_sku"],
        {k: cols[k] for k in LINGXING_FILL_KEYS if k in found},
    )
    return cols, found


def _last_nonempty_col(ws, max_scan=80):
    """按实际有内容的列计算末列，避免 openpyxl 虚高的 max_column。"""
    last = 1
    for col in range(1, max_scan + 1):
        for rn in range(1, min(ws.max_row or 1, 200) + 1):
            v = ws.cell(row=rn, column=col).value
            if v is not None and str(v).strip():
                last = max(last, col)
                break
    return last


def _ensure_lingxing_columns(ws, cols, found):
    """表内无领星数据表头时，在最后一列后追加标准数据列（不写公式列）。"""
    if any(k in found for k in LINGXING_FILL_KEYS):
        return cols, found
    start_col = max(_last_nonempty_col(ws), cols["a_msku"], cols["b_sku"]) + 1
    for offset, (key, title) in enumerate(APPEND_LINGXING_HEADERS):
        col = start_col + offset
        ws.cell(row=1, column=col, value=title)
        cols[key] = col
        found.add(key)
    logger.info("appended lingxing columns from col %s", start_col)
    return cols, found


def _looks_like_msku(text):
    t = (text or "").strip()
    if len(t) < 3:
        return False
    if t.startswith("="):
        return False
    low = t.lower()
    if low in ("seller sku", "msku", "sku", "none"):
        return False
    return True


def _find_first_data_row(ws, cols):
    """有表头则从第 2 行起读数据；否则从第 1 行。"""
    col_a = cols["a_msku"]
    h1 = _norm_header(ws.cell(row=1, column=col_a).value)
    if h1 and ("seller" in h1 or h1 == "msku"):
        return 2
    if _looks_like_msku(_cell_value(ws, 1, col_a)):
        return 1
    return 2


def _cell_value(ws, row, col):
    val = ws.cell(row=row, column=col).value
    if val is None:
        return ""
    if isinstance(val, float) and val == int(val):
        return str(int(val))
    return str(val).strip()


def _collect_rows(ws, ws_vals, cols, start_row=2):
    rows = []
    max_row = max(ws.max_row or start_row, ws_vals.max_row or start_row)
    col_a, col_b = cols["a_msku"], cols["b_sku"]

    for rn in range(start_row, max_row + 1):
        a = _cell_value(ws_vals, rn, col_a)
        if not a or a.startswith("=") or a.lower() == "none":
            a = _cell_value(ws, rn, col_a)
        if not _looks_like_msku(a):
            continue
        b = _cell_value(ws_vals, rn, col_b)
        if b.startswith("="):
            b = _cell_value(ws, rn, col_b)
        # 仓库 SKU 可空：库存接口用 B，空则回退为 MSKU
        rows.append({"row": rn, "msku": a, "sku": (b or a).strip()})
    return rows


def _resolve_cell(ws, row, col):
    cell = ws.cell(row=row, column=col)
    if isinstance(cell, MergedCell):
        for rng in ws.merged_cells.ranges:
            if cell.coordinate in rng:
                return ws.cell(row=rng.min_row, column=rng.min_col)
    return cell


def _cell_has_formula(ws, row, col):
    v = _resolve_cell(ws, row, col).value
    return isinstance(v, str) and v.strip().startswith("=")


def _set_number(ws, row, col, value):
    if _cell_has_formula(ws, row, col):
        return
    cell = _resolve_cell(ws, row, col)
    cell.value = value
    cell.number_format = "0"


def _set_text(ws, row, col, value):
    if _cell_has_formula(ws, row, col):
        return
    cell = _resolve_cell(ws, row, col)
    cell.value = value


def _set_rate_cell(ws, row, col, rate):
    if _cell_has_formula(ws, row, col):
        return
    cell = _resolve_cell(ws, row, col)
    # 领星无销量/无数据时多为 0%，不写 #ERROR 以免与 Excel 公式错误混淆
    cell.value = 0 if rate is None else rate
    cell.number_format = "0.00%"


def _write_inventory(ws, row, cols, active, inv):
    if inv:
        g, h, i = inv
    else:
        g, h, i = 0, 0, 0
    if "g_purchase" in active:
        _set_number(ws, row, cols["g_purchase"], g)
    if "h_domestic" in active:
        _set_number(ws, row, cols["h_domestic"], h)
    if "i_pending" in active:
        _set_number(ws, row, cols["i_pending"], i)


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


def _to_rate_api(v):
    """订单利润 API 的比率字段已是小数（如 0.4119 = 41.19%）。"""
    if v is None or v == "":
        return None
    try:
        return float(str(v).strip().replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def _normalize_msku(msku):
    """A 列 MSKU 与领星 seller_sku（可能带 -FBA）对齐。"""
    k = _msku_key(msku)
    if k.endswith("-FBA"):
        return k[:-4]
    return k


def _to_money(v):
    if v is None or v == "":
        return 0.0
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _msku_key(msku):
    return (msku or "").strip().upper()


def _profit_map_get(rate_map, msku):
    if not msku:
        return None
    key = _normalize_msku(msku)
    return rate_map.get(key)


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


def _fba_stock_qty(amazon_quantity_info):
    """J 列 FBA在库 = 补货建议 amazon_quantity_valid（FBA库存）。"""
    return _to_num(amazon_quantity_info.get("amazon_quantity_valid"))


def _fba_transit_qty(amazon_quantity_info):
    """K 列 FBA在途 = 补货建议 amazon_quantity_shipping。"""
    return _to_num(amazon_quantity_info.get("amazon_quantity_shipping"))


def _merge_restock_row(result, msku, aq, si):
    j = _fba_stock_qty(aq)
    k = _fba_transit_qty(aq)
    row = {
        "j": j,
        "k": k,
        "l": j + k,
        "m": _to_num(si.get("sales_total_7")),
        "n": _to_num(si.get("sales_total_14")),
        "o": _to_num(si.get("sales_total_30")),
        "p": _to_num(si.get("sales_total_60")),
    }
    if msku not in result:
        result[msku] = row
        return
    prev = result[msku]
    for key in row:
        prev[key] = prev[key] + row[key]


def _index_restock(items):
    result = {}
    for item in items:
        basic = item.get("basic_info", {})
        mfn_list = basic.get("msku_fnsku_list", [])
        msku = mfn_list[0].get("msku", "") if mfn_list else ""
        if not msku:
            continue
        aq = item.get("amazon_quantity_info", {})
        si = item.get("sales_info", {})
        _merge_restock_row(result, msku, aq, si)
    return result


def _profit_item_msku(item):
    pl = item.get("price_list") or []
    for p in pl:
        sk = p.get("seller_sku")
        if sk:
            return _normalize_msku(sk)
    return ""


def _index_order_profit_30d(items):
    """按领星 seller_sku 汇总；key 与 A 列 MSKU 对齐（去掉 -FBA 后缀）。"""
    acc = {}
    for item in items:
        key = _profit_item_msku(item)
        if not key:
            continue
        amt = _to_money(item.get("amount"))
        profit = _to_money(item.get("gross_profit"))
        spend_abs = abs(_to_money(item.get("spend")))
        gm = _to_rate_api(item.get("gross_margin"))
        sr = _to_rate_api(item.get("spend_rate"))

        bucket = acc.setdefault(
            key,
            {
                "amount": 0.0,
                "margin_w": 0.0,
                "ad_w": 0.0,
                "rows": 0,
                "single_margin": None,
                "single_ad": None,
            },
        )
        bucket["rows"] += 1
        if bucket["rows"] == 1:
            bucket["single_margin"] = gm
            bucket["single_ad"] = sr
        else:
            bucket["single_margin"] = None
            bucket["single_ad"] = None

        bucket["amount"] += amt
        if amt > 0:
            if gm is not None:
                bucket["margin_w"] += gm * amt
            else:
                bucket["margin_w"] += profit
            if sr is not None:
                bucket["ad_w"] += sr * amt
            else:
                bucket["ad_w"] += spend_abs

    margin_map = {}
    ad_map = {}
    for key, b in acc.items():
        amt = b["amount"]
        if amt <= 0:
            margin_map[key] = None
            ad_map[key] = None
            continue
        if b["rows"] == 1 and b["single_margin"] is not None:
            margin_map[key] = b["single_margin"]
        else:
            margin_map[key] = b["margin_w"] / amt
        if b["rows"] == 1 and b["single_ad"] is not None:
            ad_map[key] = abs(b["single_ad"])
        else:
            ad_map[key] = b["ad_w"] / amt
    return margin_map, ad_map


def _index_profit_refund(items):
    """90 天退款率：优先 API 字段 refund_amount_rate，按销售额加权。"""
    acc = {}
    for item in items:
        key = _profit_item_msku(item)
        if not key:
            continue
        amt = _to_money(item.get("amount"))
        rr = _to_rate_api(item.get("refund_amount_rate"))
        bucket = acc.setdefault(
            key, {"amount": 0.0, "refund_w": 0.0, "refund_amt": 0.0, "has_rate": False}
        )
        bucket["amount"] += amt
        if rr is not None and amt > 0:
            bucket["refund_w"] += rr * amt
            bucket["has_rate"] = True
        else:
            bucket["refund_amt"] += _to_money(item.get("refund_amount"))

    result = {}
    for key, b in acc.items():
        if b["amount"] > 0:
            if b["has_rate"]:
                result[key] = b["refund_w"] / b["amount"]
            else:
                result[key] = b["refund_amt"] / b["amount"]
        else:
            result[key] = None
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
