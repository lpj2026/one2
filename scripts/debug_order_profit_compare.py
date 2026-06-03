"""对比订单利润 API 汇总与领星 ERP 口径（加权、abs 广告费、日期）。"""
import asyncio
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.excel_filler import (
    _index_order_profit_30d,
    _msku_key,
    _to_money,
)
from services.lingxing_client import make_client, resolve_amazon_sids, get_order_profit

MSKU = sys.argv[1] if len(sys.argv) > 1 else "CFX-US-230496-0828"


def _row_mskus(item):
    pl = item.get("price_list") or []
    return [p.get("seller_sku", "") for p in pl if p.get("seller_sku")]


async def main():
    today = date.today()
    ranges = {
        "fill_30d": ((today - timedelta(days=30)).isoformat(), today.isoformat()),
        "erp_30d_inclusive": ((today - timedelta(days=29)).isoformat(), today.isoformat()),
    }
    client = make_client()
    try:
        sids = await resolve_amazon_sids(client)
        print("sids count:", len(sids), "sample:", sids[:5])
        for label, (start, end) in ranges.items():
            print("\n=== range %s: %s ~ %s ===" % (label, start, end))
            items = await get_order_profit(client, sids, [MSKU], start, end)
            key = _msku_key(MSKU)
            matched = []
            for item in items:
                skus = _row_mskus(item)
                if key not in {_msku_key(s) for s in skus}:
                    continue
                matched.append(item)
            print("API rows total=%s matched=%s" % (len(items), len(matched)))
            total_amount = total_profit = total_spend = 0.0
            for i, item in enumerate(matched):
                amt = _to_money(item.get("amount"))
                profit = _to_money(item.get("gross_profit"))
                spend = _to_money(item.get("spend"))
                total_amount += amt
                total_profit += profit
                total_spend += spend
                sids_in = item.get("sids") or []
                print(
                    "  [%s] sids=%s amount=%s profit=%s spend=%s "
                    "api_margin=%s api_spend_rate=%s skus=%s"
                    % (
                        i,
                        sids_in,
                        amt,
                        profit,
                        spend,
                        item.get("gross_margin"),
                        item.get("spend_rate"),
                        skus,
                    )
                )
            if total_amount > 0:
                print(
                    "WEIGHTED margin=%.4f%% ad_rate=%.4f%% ad_rate_abs=%.4f%%"
                    % (
                        total_profit / total_amount * 100,
                        total_spend / total_amount * 100,
                        abs(total_spend) / total_amount * 100,
                    )
                )
            m, a = _index_order_profit_30d(items)
            print("filler maps:", m.get(key), a.get(key))
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.get_event_loop().run_until_complete(main())
