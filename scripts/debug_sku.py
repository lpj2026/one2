"""查询单个 MSKU/SKU 在领星各接口的原始返回值，用于对账。"""
import asyncio
import json
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.excel_filler import _to_num
from services.lingxing_client import (
    make_client,
    resolve_amazon_sids,
    resolve_target_wids,
    get_restock_suggestions,
    get_order_profit,
    get_inventory_details,
)

MSKU = sys.argv[1] if len(sys.argv) > 1 else "LZY-US-10028-0770"
SKU = sys.argv[2] if len(sys.argv) > 2 else MSKU


async def main():
    today = date.today()
    d30 = (today - timedelta(days=30)).isoformat()
    d90 = (today - timedelta(days=90)).isoformat()
    today_str = today.isoformat()

    client = make_client()
    try:
        sids = await resolve_amazon_sids(client)
        wids, wh_names = await resolve_target_wids(client)
        print("sids:", sids)
        print("warehouses:", list(zip(wids, wh_names)))

        restock = await get_restock_suggestions(client, sids, [MSKU])
        profit30 = await get_order_profit(client, sids, [MSKU], d30, today_str)
        profit90 = await get_order_profit(client, sids, [MSKU], d90, today_str)
        inv = await get_inventory_details(client, [SKU], wids)
    finally:
        await client.aclose()

    print("\n=== 补货建议 共 %s 条 (MSKU=%s) ===" % (len(restock), MSKU))
    for idx, item in enumerate(restock):
        basic = item.get("basic_info", {})
        mfn = basic.get("msku_fnsku_list", [])
        msku = mfn[0].get("msku") if mfn else ""
        if msku.upper() != MSKU.upper():
            continue
        print("--- record", idx, "sid", basic.get("sid") or item.get("sid"), "---")

    for item in restock:
        basic = item.get("basic_info", {})
        mfn = basic.get("msku_fnsku_list", [])
        msku = mfn[0].get("msku") if mfn else ""
        if msku.upper() != MSKU.upper():
            continue
        aq = item.get("amazon_quantity_info", {})
        sc = item.get("scm_quantity_info", {})
        si = item.get("sales_info", {})
        j = _to_num(aq.get("amazon_quantity_valid"))
        k = _to_num(aq.get("amazon_quantity_shipping"))
        print("J FBA在库 (amazon_quantity_valid):", j)
        print("K FBA在途 (amazon_quantity_shipping):", k)
        print("L 总库存 (J+K):", j + k)
        print("sc local/oversea:", {k: sc.get(k) for k in sc if "quantity" in k})
        print("sales 7/14/30/60:", si.get("sales_total_7"), si.get("sales_total_14"),
              si.get("sales_total_30"), si.get("sales_total_60"))
        print("raw amazon_quantity_info:", json.dumps(aq, ensure_ascii=False)[:800])
        print("raw scm_quantity_info:", json.dumps(sc, ensure_ascii=False)[:800])

    print("\n=== 订单利润 30天 ===")
    for item in profit30:
        pl = item.get("price_list", [])
        sk = pl[0].get("seller_sku") if pl else ""
        if sk and sk.upper() == MSKU.upper():
            print("gross_margin (D利润率):", item.get("gross_margin"))
            print("spend_rate (广告费率):", item.get("spend_rate"))
            print("refund_amount_rate:", item.get("refund_amount_rate"))

    print("\n=== 订单利润 90天 ===")
    for item in profit90:
        pl = item.get("price_list", [])
        sk = pl[0].get("seller_sku") if pl else ""
        if sk and sk.upper() == MSKU.upper():
            print("refund_amount_rate (E退款率):", item.get("refund_amount_rate"))

    print("\n=== 全仓明细 (SKU=%s, wid筛选) ===" % SKU)
    sku_u = SKU.strip().upper()
    total_onway = total_valid = total_lock = 0
    for item in inv:
        if (item.get("sku") or "").strip().upper() != sku_u:
            continue
        onway = item.get("quantity_receive")
        valid = item.get("product_valid_num")
        lock = item.get("product_lock_num")
        print("wid=%s wh=%s onway(G)=%s valid(H)=%s lock(I)=%s" % (
            item.get("wid"), item.get("warehouse_name") or item.get("wh_name"),
            onway, valid, lock))
        total_onway += int(float(onway or 0))
        total_valid += int(float(valid or 0))
        total_lock += int(float(lock or 0))
    print("sum G/H/I:", total_onway, total_valid, total_lock)
    if not inv:
        print("(无匹配库存行，检查 B 列仓库 SKU 是否与领星 sku 字段一致)")


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
