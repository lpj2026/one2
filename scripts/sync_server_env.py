"""将本地 .env 同步到 ECS /opt/replenishment/.env 并重启服务。"""
import os
import sys
import time

import paramiko

HOST = "8.137.177.25"
REMOTE = "/opt/replenishment/.env"
LOCAL = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")


def main():
    pwd = os.environ.get("DEPLOY_SSH_PASSWORD", "").strip()
    if not pwd:
        raise SystemExit("Set DEPLOY_SSH_PASSWORD")
    if not os.path.isfile(LOCAL):
        raise SystemExit("Missing local .env: {}".format(LOCAL))

    with open(LOCAL, encoding="utf-8") as f:
        content = f.read()
    if "your_app_id" in content or "your_app_secret" in content:
        raise SystemExit(".env still has placeholder credentials")

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username="root", password=pwd, timeout=30, allow_agent=False, look_for_keys=False)
    sftp = c.open_sftp()
    sftp.put(LOCAL, REMOTE)
    sftp.close()

    cmd = (
        "cd /opt/replenishment && "
        "pkill -f 'python3 app.py' 2>/dev/null; sleep 1; "
        "(nohup python3 app.py >> app.log 2>&1 </dev/null &); "
        "sleep 3; "
        "python3 scripts/verify_lingxing.py 2>&1 | tail -20"
    )
    _, o, e = c.exec_command(cmd, timeout=120)
    out = o.read().decode(errors="replace")
    err = e.read().decode(errors="replace")
    if out:
        print(out)
    if err.strip():
        print(err, file=sys.stderr)
    c.close()
    print("DONE", REMOTE)


if __name__ == "__main__":
    main()
