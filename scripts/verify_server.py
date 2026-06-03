"""Quick check: remote code version + service up."""
import os
import sys

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

HOST = "8.137.177.25"
REMOTE = "/opt/replenishment/services/excel_filler.py"
MARKER = "_last_nonempty_col"


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    pw = os.getenv("DEPLOY_SSH_PASSWORD", "").strip()
    c.connect(HOST, username="root", password=pw, timeout=15)

    _, out, _ = c.exec_command(
        "grep -c {m} {f}; ls -la {f}; ps aux | grep '[p]ython' | grep app.py; "
        "curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:8000/".format(
            m=MARKER, f=REMOTE
        )
    )
    print(out.read().decode("utf-8", errors="replace"))
    c.close()


if __name__ == "__main__":
    main()
