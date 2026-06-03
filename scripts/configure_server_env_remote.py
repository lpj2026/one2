"""在 ECS 上拉取美国店铺 sid 并写入 .env（须在服务器执行，IP 在白名单内）。"""
import os
import re
import subprocess
import sys

import paramiko

HOST = "8.137.177.25"
REMOTE = "/opt/replenishment"
SCRIPT = r"""
import asyncio, os, sys
sys.path.insert(0, '/opt/replenishment')
os.chdir('/opt/replenishment')
from dotenv import load_dotenv
load_dotenv('/opt/replenishment/.env')
from services.lingxing_client import make_client, fetch_amazon_sids

def pick(shops):
    out = []
    for s in shops:
        sid = s.get('sid')
        if sid is None:
            continue
        name = (s.get('name') or '').upper()
        country = s.get('country') or ''
        region = (s.get('region') or '').upper()
        if name.endswith('-US') or region == 'NA' or '美' in country:
            out.append((int(sid), s.get('name') or ''))
    out.sort(key=lambda x: x[0])
    return out

async def main():
    c = make_client()
    try:
        shops = await fetch_amazon_sids(c)
    finally:
        await c.aclose()
    picked = pick(shops)
    for sid, name in picked:
        print('%s\t%s' % (sid, name))
    print('SIDS_LINE=' + ','.join(str(s) for s, _ in picked))

asyncio.get_event_loop().run_until_complete(main())
"""


def main():
    pwd = os.environ.get("DEPLOY_SSH_PASSWORD", "").strip()
    if not pwd:
        raise SystemExit("Set DEPLOY_SSH_PASSWORD")

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username="root", password=pwd, timeout=30)

    sftp = c.open_sftp()
    remote_py = REMOTE + "/scripts/_configure_env_run.py"
    with sftp.open(remote_py, "w") as f:
        f.write(SCRIPT.encode("utf-8"))
    sftp.close()

    _, o, e = c.exec_command(
        "cd /opt/replenishment && python3 scripts/_configure_env_run.py 2>&1",
        timeout=90,
    )
    out = o.read().decode("utf-8", errors="replace")
    err = e.read().decode("utf-8", errors="replace")
    if err.strip():
        print(err, file=sys.stderr)
    sids_line = ""
    shops = []
    for line in out.splitlines():
        if line.startswith("SIDS_LINE="):
            sids_line = line.split("=", 1)[1].strip()
        elif "\t" in line:
            sid, name = line.split("\t", 1)
            shops.append((sid, name))
    if not sids_line:
        print(out)
        raise SystemExit("Failed to fetch shops on server")

    print("Configured %s US shops:" % len(shops))
    for sid, name in shops[:5]:
        print(" ", sid, name)
    if len(shops) > 5:
        print(" ... +%s more" % (len(shops) - 5))

    _, o2, _ = c.exec_command("cat /opt/replenishment/.env", timeout=30)
    content = o2.read().decode("utf-8", errors="replace")

    lines = content.splitlines()
    new_lines = []
    has_sids = has_ccy = False
    for line in lines:
        if line.startswith("LINGXING_AMAZON_SIDS="):
            new_lines.append("LINGXING_AMAZON_SIDS=" + sids_line)
            has_sids = True
        elif line.startswith("LINGXING_PROFIT_CURRENCY="):
            new_lines.append("LINGXING_PROFIT_CURRENCY=USD")
            has_ccy = True
        else:
            new_lines.append(line)
    if not has_sids:
        new_lines.append("LINGXING_AMAZON_SIDS=" + sids_line)
    if not has_ccy:
        new_lines.append("LINGXING_PROFIT_CURRENCY=USD")
    new_content = "\n".join(new_lines) + "\n"

    sftp = c.open_sftp()
    with sftp.open(REMOTE + "/.env", "w") as f:
        f.write(new_content.encode("utf-8"))
    sftp.close()

    restart = (
        "cd /opt/replenishment && pkill -f 'python3 app.py' 2>/dev/null; sleep 1; "
        "nohup python3 app.py >> app.log 2>&1 </dev/null & sleep 3; "
        "grep -E 'LINGXING_AMAZON_SIDS|LINGXING_PROFIT_CURRENCY' .env; "
        "curl -s -o /dev/null -w 'http:%{http_code}' http://127.0.0.1:8000/"
    )
    _, o3, _ = c.exec_command(restart, timeout=30)
    print("\n", o3.read().decode("utf-8", errors="replace"))
    c.close()
    print("DONE")


if __name__ == "__main__":
    main()
