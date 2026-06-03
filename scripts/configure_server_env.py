"""拉取领星美国店铺 sid，更新服务器 .env 中的 LINGXING_AMAZON_SIDS / PROFIT_CURRENCY。"""
import asyncio
import os
import re
import sys

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv(os.path.join(ROOT, ".env"))

from services.lingxing_client import make_client, fetch_amazon_sids

HOST = "8.137.177.25"
REMOTE_ENV = "/opt/replenishment/.env"


def _pick_us_sids(shops):
    picked = []
    for s in shops:
        sid = s.get("sid")
        if sid is None:
            continue
        name = (s.get("name") or "").upper()
        country = s.get("country") or ""
        region = (s.get("region") or "").upper()
        if name.endswith("-US") or name.endswith("-US ") or region == "NA" or "美" in country:
            picked.append((int(sid), s.get("name") or ""))
    picked.sort(key=lambda x: x[0])
    return picked


def _update_env_text(content, sids, currency="USD"):
    lines = content.splitlines()
    out = []
    seen_sids = seen_currency = False
    for line in lines:
        if line.startswith("LINGXING_AMAZON_SIDS="):
            out.append("LINGXING_AMAZON_SIDS=" + ",".join(str(s) for s in sids))
            seen_sids = True
            continue
        if line.startswith("LINGXING_PROFIT_CURRENCY="):
            out.append("LINGXING_PROFIT_CURRENCY=" + currency)
            seen_currency = True
            continue
        out.append(line)
    if not seen_sids:
        out.append("LINGXING_AMAZON_SIDS=" + ",".join(str(s) for s in sids))
    if not seen_currency:
        out.append("LINGXING_PROFIT_CURRENCY=" + currency)
    return "\n".join(out) + ("\n" if content.endswith("\n") else "")


async def fetch_sids():
    client = make_client()
    try:
        shops = await fetch_amazon_sids(client)
    finally:
        await client.aclose()
    return _pick_us_sids(shops)


def main():
    pwd = os.environ.get("DEPLOY_SSH_PASSWORD", "").strip()
    if not pwd:
        raise SystemExit("Set DEPLOY_SSH_PASSWORD")

    picked = asyncio.get_event_loop().run_until_complete(fetch_sids())
    if not picked:
        raise SystemExit("No US shops found from Lingxing API")

    sids = [sid for sid, _ in picked]
    print("US shops (%s):" % len(picked))
    for sid, name in picked:
        print("  %s\t%s" % (sid, name))
    print("\nLINGXING_AMAZON_SIDS=" + ",".join(str(s) for s in sids))

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username="root", password=pwd, timeout=30)
    sftp = c.open_sftp()
    with sftp.open(REMOTE_ENV, "r") as f:
        content = f.read().decode("utf-8", errors="replace")
    new_content = _update_env_text(content, sids)
    with sftp.open(REMOTE_ENV, "w") as f:
        f.write(new_content.encode("utf-8"))
    sftp.close()

    cmd = (
        "cd /opt/replenishment && "
        "pkill -f 'python3 app.py' 2>/dev/null; sleep 1; "
        "nohup python3 app.py >> app.log 2>&1 </dev/null & sleep 3; "
        "python3 -c \"import os;from dotenv import load_dotenv;load_dotenv();"
        "print('SIDS',os.getenv('LINGXING_AMAZON_SIDS','')[:80]+'...');"
        "print('CCY',os.getenv('LINGXING_PROFIT_CURRENCY'))\""
    )
    _, o, e = c.exec_command(cmd, timeout=60)
    print("\n=== server after restart ===")
    print(o.read().decode("utf-8", errors="replace"))
    err = e.read().decode("utf-8", errors="replace")
    if err.strip():
        print(err, file=sys.stderr)
    c.close()
    print("DONE", REMOTE_ENV)


if __name__ == "__main__":
    main()
