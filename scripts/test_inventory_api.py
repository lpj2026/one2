"""单独测试库存明细分页拉取（部署后在 ECS 上运行）。"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv()

from services.lingxing_client import (
    make_client,
    resolve_target_wids,
    get_inventory_details,
    _get_token,
)


async def main():
    # 用常见测试 SKU；若仓库无匹配则只验证接口不 500
    skus = os.getenv("TEST_SKUS", "TEST-SKU-001,TEST-SKU-002").split(",")
    skus = [s.strip() for s in skus if s.strip()]
    client = make_client()
    try:
        await _get_token(client)
        print("token ok")
        wids, names = await resolve_target_wids(client)
        print("wids", wids, names[:3] if names else [])
        rows = await get_inventory_details(client, skus, wids)
        print("inventory rows", len(rows))
        for r in rows[:5]:
            print(" ", r.get("sku"), r.get("wid"), r.get("product_valid_num"))
    finally:
        await client.aclose()


if __name__ == "__main__":
    try:
        asyncio.get_event_loop().run_until_complete(main())
    except Exception as e:
        print("FAIL", e)
        raise SystemExit(1)
