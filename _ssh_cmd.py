"""One-off remote command via SSH. Password: DEPLOY_SSH_PASSWORD env."""
import os
import sys

import paramiko

pwd = os.environ.get("DEPLOY_SSH_PASSWORD", "").strip()
if not pwd:
    raise SystemExit("Set DEPLOY_SSH_PASSWORD")

cmd = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "pgrep -af app.py; curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("8.137.177.25", username="root", password=pwd, timeout=30, allow_agent=False, look_for_keys=False)
chan = c.get_transport().open_session()
chan.settimeout(120)
chan.exec_command(cmd)
out = b""
while True:
    if chan.recv_ready():
        out += chan.recv(4096)
    if chan.exit_status_ready():
        break
    if not chan.recv_ready():
        import time

        time.sleep(0.2)
print(out.decode(errors="replace"))
c.close()
