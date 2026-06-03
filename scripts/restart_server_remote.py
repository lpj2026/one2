"""Restart replenishment service on ECS and print diagnostics."""
import os
import sys

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = "8.137.177.25"
USER = "root"
REMOTE_DIR = "/opt/replenishment"


def main():
    pwd = os.getenv("DEPLOY_SSH_PASSWORD", "").strip()
    if not pwd:
        sys.exit("Set DEPLOY_SSH_PASSWORD")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=pwd, timeout=30, allow_agent=False, look_for_keys=False)

    def run(label, cmd, timeout=60):
        print("\n===", label, "===")
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        if out.strip():
            print(out.rstrip())
        if err.strip():
            print("stderr:", err.rstrip())
        return out

    run(
        "stop",
        "pkill -f 'python3 app.py' 2>/dev/null || true; sleep 2; pgrep -af 'python3 app.py' || echo stopped",
    )
    run(
        "start",
        (
            f"cd {REMOTE_DIR} && "
            "export UVICORN_RELOAD=0 && "
            "nohup python3 app.py >> app.log 2>&1 </dev/null & disown; "
            "sleep 6; "
            "pgrep -af 'python3 app.py' && "
            "curl -s -o /dev/null -w 'http:%{{http_code}}\\n' http://127.0.0.1:8000/ && "
            "tail -8 app.log"
        ),
        timeout=90,
    )
    run("port", "ss -tlnp | grep 8000 || netstat -tlnp 2>/dev/null | grep 8000 || echo no_listener")

    client.close()
    print("\nDONE http://%s:8000" % HOST)


if __name__ == "__main__":
    main()
