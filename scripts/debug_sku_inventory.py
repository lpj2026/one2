"""全库扫描某 SKU 的库存明细行。"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.lingxing_client import make_client, _api_post_inventory

SKU = (sys.argv[1] if len(sys.argv) > 1 else "LZY-US-10028-0770").strip().upper()
PAGE = 800


async def main():
    client = make_client()
    hits = []
    try:
        offset = 0
        pages = 0
        while offset < 50000:
            data = await _api_post_inventory(
                client, {"offset": offset, "length": PAGE}
            )
            page = data.get("data", []) or []
            pages += 1
            for item in page:
                if (item.get("sku") or "").strip().upper() == SKU:
                    hits.append(item)
            if len(page) < PAGE:
                break
            offset += PAGE
        print("SKU", SKU, "pages", pages, "hits", len(hits))
        for item in hits:
            print(
                "wid=%s wh=%s onway=%s valid=%s lock=%s"
                % (
                    item.get("wid"),
                    item.get("warehouse_name") or item.get("wh_name"),
                    item.get("quantity_receive"),
                    item.get("product_valid_num"),
                    item.get("product_lock_num"),
                )
            )
    finally:
        await client.aclose()


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
