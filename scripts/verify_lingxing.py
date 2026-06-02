"""领星 OpenAPI 自检：token + 店铺列表。部署或改配置后应先运行。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

from services.lingxing_client import (
    AMAZON_SIDS,
    APP_ID,
    validate_lingxing_config,
    make_client,
    _get_token,
    fetch_amazon_sids,
)


async def main():
    validate_lingxing_config()
    print("APP_ID:", APP_ID[:8] + "..." if len(APP_ID) > 8 else APP_ID)
    client = make_client()
    try:
        await _get_token(client)
        print("OK token")
        shops = await fetch_amazon_sids(client)
        print("shops:", len(shops))
        for s in shops[:15]:
            print("  sid={sid} name={name} country={country} status={status}".format(**s))
        if not AMAZON_SIDS:
            us = [
                str(s["sid"])
                for s in shops
                if s.get("sid") is not None
                and (
                    (s.get("country") or "").find("美") >= 0
                    or (s.get("region") or "").upper() == "NA"
                )
            ]
            suggest = us or [str(s["sid"]) for s in shops if s.get("sid") is not None]
            print("suggest LINGXING_AMAZON_SIDS=" + ",".join(suggest[:10]))
        else:
            print("configured SIDS:", AMAZON_SIDS)
    finally:
        await client.aclose()
    return 0


if __name__ == "__main__":
    try:
        loop = asyncio.get_event_loop()
        code = loop.run_until_complete(main())
        raise SystemExit(code)
    except Exception as e:
        print("FAIL:", e, file=sys.stderr)
        raise SystemExit(1)
