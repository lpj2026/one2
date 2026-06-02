"""对比订单利润 API 与后台筛选条件。"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.lingxing_client import make_client, resolve_amazon_sids, get_order_profit

MSKU = sys.argv[1] if len(sys.argv) > 1 else "LZY-US-10028-0770"
START = sys.argv[2] if len(sys.argv) > 2 else "2024-05-04"
END = sys.argv[3] if len(sys.argv) > 3 else "2024-06-02"


async def main():
    client = make_client()
    try:
        sids = await resolve_amazon_sids(client)
        print("sids count:", len(sids))
        items = await get_order_profit(client, sids, [MSKU], START, END)
        print("range", START, "~", END, "rows", len(items))
        for item in items:
            pl = item.get("price_list", [])
            skus = [p.get("seller_sku") for p in pl if p.get("seller_sku")]
            print(
                "seller_sku=%s gross_margin=%s gross_profit=%s sales=%s refund_rate=%s"
                % (
                    skus or "?",
                    item.get("gross_margin"),
                    item.get("gross_profit"),
                    item.get("sales_num") or item.get("sales"),
                    item.get("refund_amount_rate"),
                )
            )
        margins = []
        for item in items:
            pl = item.get("price_list", [])
            if not pl:
                continue
            sk = pl[0].get("seller_sku", "")
            if MSKU.upper() not in sk.upper():
                continue
            try:
                margins.append(float(item.get("gross_margin")))
            except (TypeError, ValueError):
                pass
        if margins:
            print("exact match rows:", len(margins), "margins:", margins)
            if len(margins) > 1:
                avg = sum(margins) / len(margins)
                print("system averages pairs ->", avg)
    finally:
        await client.aclose()


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
