"""Deploy Daggregation to Aliyun ECS via SFTP + SSH."""
import os
import sys
import time

import paramiko

HOST = "8.137.177.25"
USER = "root"
REMOTE_DIR = "/opt/replenishment"


def _load_password():
    return os.getenv("DEPLOY_SSH_PASSWORD", "").strip()
LOCAL_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FILES = [
    "app.py",
    "requirements.txt",
    "requirements-py36.txt",
    "Dockerfile",
    ".dockerignore",
    ".env.example",
]
UPLOAD_DIRS = ["services", "static", "scripts"]


def mkdir_p(sftp, remote):
    parts = remote.strip("/").split("/")
    path = ""
    for p in parts:
        path += "/" + p
        try:
            sftp.stat(path)
        except FileNotFoundError:
            sftp.mkdir(path)


def upload_dir(sftp, local, remote):
    mkdir_p(sftp, remote)
    for name in os.listdir(local):
        if name == "__pycache__":
            continue
        lp = os.path.join(local, name)
        rp = remote.rstrip("/") + "/" + name
        if os.path.isdir(lp):
            upload_dir(sftp, lp, rp)
        else:
            print("  upload", rp)
            sftp.put(lp, rp)


def main():
    print("connect", HOST)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    def load_keys():
        keys = []
        for path in (
            os.path.expanduser("~/.ssh/alibaba_ed25519"),
            os.path.expanduser("~/.ssh/alibaba_server"),
        ):
            if not os.path.isfile(path):
                continue
            try:
                keys.append(paramiko.Ed25519Key.from_private_key_file(path))
            except Exception:
                try:
                    keys.append(paramiko.RSAKey.from_private_key_file(path))
                except Exception:
                    pass
        return keys

    pkeys = load_keys()
    last_err = None
    tries = []
    if pkeys:
        tries.append({"pkey": pkeys[0], "allow_agent": False, "look_for_keys": False})
        if len(pkeys) > 1:
            tries.append({"pkey": pkeys[1], "allow_agent": False, "look_for_keys": False})
    pwd = _load_password()
    if pwd:
        tries.append({"password": pwd, "allow_agent": False, "look_for_keys": False})
    if not tries:
        raise SystemExit("No SSH key or DEPLOY_SSH_PASSWORD configured")
    for kw in tries:
        try:
            client.connect(HOST, username=USER, timeout=30, **kw)
            last_err = None
            break
        except Exception as e:
            last_err = e
    if last_err:
        print("SSH connect failed:", last_err)
        sys.exit(1)

    print("connected")
    sftp = client.open_sftp()
    mkdir_p(sftp, REMOTE_DIR)

    for f in UPLOAD_FILES:
        lp = os.path.join(LOCAL_DIR, f)
        if os.path.isfile(lp):
            rp = REMOTE_DIR + "/" + f
            print("upload", rp)
            sftp.put(lp, rp)

    for d in UPLOAD_DIRS:
        upload_dir(sftp, os.path.join(LOCAL_DIR, d), REMOTE_DIR + "/" + d)

    sftp.close()

    cmd = (
        f"cd {REMOTE_DIR} && "
        "pip3 install -r requirements-py36.txt -q 2>/dev/null; "
        "sed -i 's/\\r$//' scripts/start_server.sh 2>/dev/null; "
        "chmod +x scripts/start_server.sh 2>/dev/null; "
        "bash scripts/start_server.sh"
    )
    print("restart service...")
    stdin, stdout, stderr = client.exec_command(cmd, timeout=120)
    exit_status = stdout.channel.recv_exit_status()
    out = stdout.read().decode(errors="replace")
    err = stderr.read().decode(errors="replace")
    if out.strip():
        print(out.rstrip())
    if err.strip():
        print("stderr:", err.rstrip())
    if exit_status != 0:
        print("restart exit code:", exit_status)

    client.close()
    print("DONE http://%s:8000" % HOST)


if __name__ == "__main__":
    main()
