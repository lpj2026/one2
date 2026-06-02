"""对运行中的服务 POST /api/fill 做端到端冒烟测试。"""
import os
import sys

import httpx

BASE = os.getenv("TEST_BASE_URL", "http://8.137.177.25:8000")
xlsx = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_test_input.xlsx")
if not os.path.isfile(xlsx):
    raise SystemExit("run make_test_xlsx.py first")


def main():
    with open(xlsx, "rb") as f:
        r = httpx.post(
            BASE + "/api/fill",
            files={"file": ("test.xlsx", f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            timeout=300,
        )
    if r.headers.get("content-type", "").startswith("application/json"):
        print("FAIL json:", r.text[:500])
        return 1
    if r.status_code != 200:
        print("FAIL status", r.status_code, r.text[:300])
        return 1
    out = os.path.join(os.path.dirname(xlsx), "_test_output.xlsx")
    with open(out, "wb") as f:
        f.write(r.content)
    print("OK saved", out, "bytes", len(r.content))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
