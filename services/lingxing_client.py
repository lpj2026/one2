"""领星 OpenAPI 客户端：Token 获取 + 签名 + 业务 API 封装。"""

import asyncio
import hashlib
import base64
import json
import os
import time
import logging
from urllib.parse import urlencode

import httpx
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

logger = logging.getLogger(__name__)

BASE_URL = os.getenv("LINGXING_BASE_URL", "https://openapi.lingxing.com")
APP_ID = os.getenv("LINGXING_APP_ID", "")
APP_SECRET = os.getenv("LINGXING_APP_SECRET", "")
AMAZON_SIDS = [
    int(s.strip())
    for s in os.getenv("LINGXING_AMAZON_SIDS", "").split(",")
    if s.strip().isdigit()
]

WAREHOUSE_KEYWORDS = [
    k.strip()
    for k in os.getenv(
        "LINGXING_WAREHOUSE_KEYWORDS", "CTUAMZ-US1,CTUAMZ-US2,CTUAMZ-US3,本地"
    ).split(",")
    if k.strip()
]
EXPLICIT_WIDS = [
    int(w.strip())
    for w in os.getenv("LINGXING_WAREHOUSE_WIDS", "").split(",")
    if w.strip().isdigit()
]

PROFIT_CURRENCY = os.getenv("LINGXING_PROFIT_CURRENCY", "").strip()
MSKU_BATCH = int(os.getenv("LINGXING_MSKU_BATCH", "100"))
SKU_BATCH = int(os.getenv("LINGXING_SKU_BATCH", "50"))
INVENTORY_PAGE_SIZE = int(os.getenv("LINGXING_INVENTORY_PAGE_SIZE", "800"))
INVENTORY_DELAY = float(os.getenv("LINGXING_INVENTORY_DELAY", "1.2"))
INVENTORY_PATH = "/erp/sc/routing/data/local_inventory/inventoryDetails"
_inventory_lock_obj = None
_last_inventory_call = 0.0


def _get_inventory_lock():
    global _inventory_lock_obj
    if _inventory_lock_obj is None:
        _inventory_lock_obj = asyncio.Lock()
    return _inventory_lock_obj

_PLACEHOLDER_APP_IDS = frozenset({"", "your_app_id", "changeme"})
_PLACEHOLDER_SECRETS = frozenset({"", "your_app_secret", "changeme"})


def validate_lingxing_config():
    """启动前检查凭证，避免占位符导致 app not exist。"""
    problems = []
    if APP_ID in _PLACEHOLDER_APP_IDS:
        problems.append(
            "LINGXING_APP_ID 未配置（仍为 .env.example 占位符 your_app_id）"
        )
    if APP_SECRET in _PLACEHOLDER_SECRETS:
        problems.append(
            "LINGXING_APP_SECRET 未配置（仍为 .env.example 占位符 your_app_secret）"
        )
    if problems:
        raise RuntimeError(
            "领星 OpenAPI 凭证无效: {}. 请在 /opt/replenishment/.env 填写开放平台 AppId/AppSecret。".format(
                "; ".join(problems)
            )
        )


def _token_error_hint(data):
    msg = (data.get("msg") or data.get("message") or "").lower()
    code = str(data.get("code", ""))
    if code == "2001001" or "app not exist" in msg:
        return (
            "AppId 不存在或无效，请核对 ERP【设置→开放接口】中的 AppId 与 .env 中 LINGXING_APP_ID 是否一致"
        )
    if "ip" in msg and "not allowed" in msg:
        return "当前服务器公网 IP 未加入领星开放接口白名单"
    return None

_proxy = os.getenv("LINGXING_HTTPS_PROXY") or os.getenv("HTTPS_PROXY") or None
_token_cache = {"token": None, "expires_at": 0}
_wid_cache = {"wids": None, "names": None, "expires_at": 0}
_WID_CACHE_TTL = 3600


def _chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _norm_wid(wid):
    try:
        return int(wid)
    except (TypeError, ValueError):
        return None


def _sign(params):
    keys = sorted(params.keys())
    parts = []
    for k in keys:
        v = params[k]
        if v is None or v == "":
            continue
        if isinstance(v, (dict, list)):
            parts.append(
                "{}={}".format(k, json.dumps(v, sort_keys=True, separators=(",", ":")))
            )
        else:
            parts.append("{}={}".format(k, v))
    canonical = "&".join(parts)
    md5_hex = hashlib.md5(canonical.encode("utf-8")).hexdigest().upper()
    key_bytes = APP_ID.encode("utf-8")[:16]
    cipher = AES.new(key_bytes, AES.MODE_ECB)
    padded = pad(md5_hex.encode("utf-8"), 16)
    return base64.b64encode(cipher.encrypt(padded)).decode("utf-8")


def make_client():
    kwargs = {
        "timeout": 120,
        "limits": httpx.Limits(max_connections=30, max_keepalive_connections=20),
    }
    if _proxy:
        kwargs["proxy"] = _proxy
    return httpx.AsyncClient(**kwargs)


async def _get_token(client, retries=4):
    now = time.time()
    if _token_cache["token"] and now < _token_cache["expires_at"] - 60:
        return _token_cache["token"]

    url = "{}/api/auth-server/oauth/access-token".format(BASE_URL)
    body = urlencode({"appId": APP_ID, "appSecret": APP_SECRET})
    last_detail = None
    for attempt in range(retries):
        resp = await client.post(
            url,
            content=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
        data = resp.json()
        code = int(data.get("code", -1))
        if code in (200, 0) and data.get("data", {}).get("access_token"):
            token = data["data"]["access_token"]
            expires_in = int(data["data"].get("expires_in", 7200))
            _token_cache["token"] = token
            _token_cache["expires_at"] = now + expires_in
            logger.info("token refreshed")
            return token
        hint = _token_error_hint(data)
        last_detail = "get token failed: {}".format(data)
        if hint:
            last_detail = "{} ({})".format(last_detail, hint)
        if attempt + 1 < retries and code in (500, 3001008):
            wait = 1.5 * (attempt + 1)
            logger.warning("token attempt %s failed, retry in %ss", attempt + 1, wait)
            await asyncio.sleep(wait)
            continue
        raise RuntimeError(last_detail)
    raise RuntimeError(last_detail)


def _is_retryable_api_code(code):
    return code in (500, 3001008)


async def _api_post(client, path, body, retries=4):
    last_err = None
    for attempt in range(retries):
        token = await _get_token(client)
        timestamp = str(int(time.time()))
        qp = {"app_key": APP_ID, "timestamp": timestamp, "access_token": token}
        sig = _sign({**qp, **body})
        qp["sign"] = sig

        url = "{}{}".format(BASE_URL, path)
        resp = await client.post(
            url, params=qp, json=body, headers={"Content-Type": "application/json"}, timeout=120
        )
        data = resp.json()
        code = int(data.get("code", -1))
        if code == 0:
            return data
        msg = data.get("msg") or data.get("message", "unknown error")
        last_err = RuntimeError("API error {} code={}: {}".format(path, code, msg))
        if _is_retryable_api_code(code) and attempt + 1 < retries:
            wait = 2.0 * (attempt + 1)
            logger.warning(
                "API %s code=%s, retry %s/%s in %ss: %s",
                path,
                code,
                attempt + 1,
                retries,
                wait,
                msg,
            )
            await asyncio.sleep(wait)
            continue
        raise last_err
    raise last_err


async def _api_post_inventory(client, body):
    """库存明细接口令牌桶=1，串行+间隔+更多重试。"""
    global _last_inventory_call
    async with _get_inventory_lock():
        now = time.time()
        gap = INVENTORY_DELAY - (now - _last_inventory_call)
        if gap > 0:
            await asyncio.sleep(gap)
        data = await _api_post(client, INVENTORY_PATH, body, retries=8)
        _last_inventory_call = time.time()
        return data


def _warehouse_name_matches(name):
    upper = (name or "").upper()
    for kw in WAREHOUSE_KEYWORDS:
        if kw.upper() in upper:
            return True
    return False


async def _fetch_all_warehouses(client, wh_type):
    items = []
    offset = 0
    while True:
        body = {"is_delete": "0", "offset": offset, "length": 1000}
        if wh_type is not None:
            body["type"] = wh_type
        data = await _api_post(
            client, "/erp/sc/data/local_inventory/warehouse", body
        )
        page = data.get("data", [])
        if not page:
            break
        items.extend(page)
        if len(page) < 1000:
            break
        offset += 1000
    return items


async def resolve_amazon_sids(client):
    """返回配置的 sid；未配置时自动取名称以 -US 结尾的亚马逊店铺。"""
    if AMAZON_SIDS:
        return AMAZON_SIDS
    shops = await fetch_amazon_sids(client)
    picked = []
    for row in shops:
        sid = row.get("sid")
        name = (row.get("name") or "").upper()
        if sid is None:
            continue
        if name.endswith("-US") or name.endswith("-US "):
            picked.append(int(sid))
    if not picked:
        for row in shops:
            sid = row.get("sid")
            if sid is not None and (row.get("region") or "").upper() == "NA":
                picked.append(int(sid))
    if not picked:
        raise RuntimeError(
            "LINGXING_AMAZON_SIDS 未配置，且无法从店铺列表自动识别美国店铺，请在 .env 填写 sid"
        )
    logger.info("auto resolved %s amazon sids (-US)", len(picked))
    return picked


async def fetch_amazon_sids(client):
    """从领星拉取全部亚马逊店铺 sid（用于自动填充 .env）。"""
    token = await _get_token(client)
    timestamp = str(int(time.time()))
    qp = {"app_key": APP_ID, "timestamp": timestamp, "access_token": token}
    sig = _sign(dict(qp))
    qp["sign"] = sig
    url = "{}/erp/sc/data/seller/lists".format(BASE_URL)
    resp = await client.get(url, params=qp, timeout=60)
    data = resp.json()
    code = int(data.get("code", -1))
    if code != 0:
        msg = data.get("msg") or data.get("message", "unknown error")
        raise RuntimeError("seller lists failed code={}: {}".format(code, msg))
    rows = data.get("data") or []
    return [
        {
            "sid": row.get("sid"),
            "name": row.get("name"),
            "country": row.get("country"),
            "region": row.get("region"),
            "status": row.get("status"),
        }
        for row in rows
    ]


async def resolve_target_wids(client):
    """查询仓库列表，按名称关键词或显式 WID 配置解析目标仓库。"""
    now = time.time()
    if _wid_cache["wids"] and now < _wid_cache["expires_at"]:
        return _wid_cache["wids"], _wid_cache["names"]

    if EXPLICIT_WIDS:
        wids = list(EXPLICIT_WIDS)
        _wid_cache.update(
            {"wids": wids, "names": ["explicit:{}".format(w) for w in wids], "expires_at": now + _WID_CACHE_TTL}
        )
        logger.info("warehouses (explicit WIDs): {}".format(wids))
        return wids, _wid_cache["names"]

    seen = set()
    matched = []
    for wh_type in (1, 3):
        for wh in await _fetch_all_warehouses(client, wh_type):
            wid = wh.get("wid")
            if not wid or wid in seen:
                continue
            seen.add(wid)
            name = wh.get("name") or wh.get("t_warehouse_name") or ""
            if _warehouse_name_matches(name):
                matched.append((int(wid), name))

    wids = [w for w, _ in matched]
    names = [n for _, n in matched]
    if not wids:
        all_names = []
        for wh_type in (1, 3):
            for wh in await _fetch_all_warehouses(client, wh_type):
                all_names.append("{}(wid={},type={})".format(
                    wh.get("name"), wh.get("wid"), wh.get("type")
                ))
        logger.warning(
            "no warehouse matched keywords %s; available: %s",
            WAREHOUSE_KEYWORDS,
            ", ".join(all_names[:30]) or "(empty)",
        )
    else:
        logger.info("warehouses matched: %s", list(zip(wids, names)))

    _wid_cache.update({"wids": wids, "names": names, "expires_at": now + _WID_CACHE_TTL})
    return wids, names


async def get_restock_suggestions(client, sid_list, msku_list):
    if not msku_list:
        return []

    async def _fetch_batch(batch):
        items = []
        offset = 0
        while True:
            data = await _api_post(
                client,
                "/erp/sc/routing/restocking/analysis/getSummaryList",
                {
                    "data_type": 2,
                    "sid_list": [str(s) for s in sid_list],
                    "msku_list": batch,
                    "offset": offset,
                    "length": 50,
                },
            )
            page = data.get("data", [])
            if not page:
                break
            items.extend(page)
            if len(page) < 50:
                break
            offset += 50
        return items

    items = []
    batches = list(_chunks(msku_list, MSKU_BATCH))
    for batch in batches:
        items.extend(await _fetch_batch(batch))
    logger.info("restock: {} items ({} msku batches)".format(len(items), len(batches)))
    return items


async def get_order_profit(client, sid_list, msku_list, start_date, end_date):
    if not msku_list:
        return []

    async def _fetch_batch(batch):
        items = []
        offset = 0
        while True:
            body = {
                "sids": sid_list,
                "searchField": "seller_sku",
                "searchValue": batch,
                "startDate": start_date,
                "endDate": end_date,
                "offset": offset,
                "length": 5000,
            }
            if PROFIT_CURRENCY:
                body["currencyCode"] = PROFIT_CURRENCY
            data = await _api_post(
                client,
                "/basicOpen/finance/mreport/OrderProfit",
                body,
            )
            page = data.get("data", [])
            if not page:
                break
            items.extend(page)
            if len(page) < 5000:
                break
            offset += 5000
        return items

    items = []
    batches = list(_chunks(msku_list, MSKU_BATCH))
    for batch in batches:
        items.extend(await _fetch_batch(batch))
    logger.info(
        "order_profit({}~{}): {} items ({} batches)".format(
            start_date, end_date, len(items), len(batches)
        )
    )
    return items


async def get_inventory_details(client, sku_list, target_wids):
    """按仓库 wid 分页拉库存，本地筛 SKU（避免按 SKU 逐条调接口，该接口令牌桶容量=1）。"""
    if not sku_list:
        return []

    sku_set = {s.strip().upper() for s in sku_list if s and s.strip()}
    wid_set = set(target_wids or [])
    wid_str = ",".join(str(w) for w in target_wids) if target_wids else ""

    items = []
    offset = 0
    pages = 0
    while True:
        body = {"offset": offset, "length": INVENTORY_PAGE_SIZE}
        if wid_str:
            body["wid"] = wid_str
        data = await _api_post_inventory(client, body)
        page = data.get("data", []) or []
        pages += 1
        for item in page:
            item_wid = _norm_wid(item.get("wid"))
            if wid_set and item_wid not in wid_set:
                continue
            item_sku = (item.get("sku") or "").strip().upper()
            if item_sku in sku_set:
                items.append(item)
        if len(page) < INVENTORY_PAGE_SIZE:
            break
        offset += INVENTORY_PAGE_SIZE

    logger.info(
        "inventory: {} rows, {} skus, {} pages, wids={}".format(
            len(items), len(sku_set), pages, wid_str or "(all)"
        )
    )
    return items
