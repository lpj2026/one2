import os
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "deploy_bundle.zip")
INCLUDE = ["app.py", "requirements.txt", "Dockerfile", ".dockerignore", ".env.example", "deploy_remote.py"]
DIRS = ["services", "static"]


def main():
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in INCLUDE:
            p = os.path.join(ROOT, f)
            if os.path.isfile(p):
                zf.write(p, f)
        for d in DIRS:
            for dirpath, _, files in os.walk(os.path.join(ROOT, d)):
                for fn in files:
                    if fn.endswith(".pyc") or "__pycache__" in dirpath:
                        continue
                    full = os.path.join(dirpath, fn)
                    arc = os.path.relpath(full, ROOT)
                    zf.write(full, arc)
    print("created", OUT)


if __name__ == "__main__":
    main()
