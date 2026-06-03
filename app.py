"""补货表自动填充 — FastAPI 应用。"""

import asyncio
import logging
import os
import re
import tempfile
import time
import uuid
from urllib.parse import quote

from dotenv import load_dotenv

load_dotenv()

import uvicorn
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response

from services.excel_filler import fill_excel
from services.lingxing_client import (
    validate_lingxing_config,
    make_client,
    _get_token,
    fetch_amazon_sids,
    AMAZON_SIDS,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="补货表自动填充")

# job_id -> {status, error, out_path, out_name, created_at}
_fill_jobs = {}
_JOB_TTL = 3600


@app.on_event("startup")
async def startup():
    validate_lingxing_config()
    sid_count = len(AMAZON_SIDS)
    client = make_client()
    try:
        await _get_token(client)
        logger.info("startup: token ok, configured SIDS=%s", sid_count)
        if sid_count == 0:
            shops = await fetch_amazon_sids(client)
            us = [
                str(s["sid"])
                for s in shops
                if s.get("sid") is not None
                and str(s.get("name", "")).upper().endswith("-US")
            ]
            logger.info(
                "startup: auto -US sids available (%s shops), e.g. %s",
                len(us),
                ",".join(us[:8]) or "none",
            )
    except Exception as e:
        logger.error("startup token check failed (service still up): %s", e)
    finally:
        await client.aclose()


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


def _content_disposition_attachment(filename):
    """HTTP 头仅支持 latin-1；中文文件名用 filename* (RFC 5987)。"""
    filename = (filename or "filled.xlsx").replace("\\", "_").replace('"', "_")
    try:
        filename.encode("latin-1")
        return 'attachment; filename="{}"'.format(filename)
    except UnicodeEncodeError:
        ext = ".xlsx"
        if "." in filename:
            ext = "." + filename.rsplit(".", 1)[-1]
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or ("filled" + ext)
        if not ascii_name.endswith(ext):
            ascii_name = (ascii_name.rstrip("._") or "filled") + ext
        utf8_part = quote(filename, safe="")
        return 'attachment; filename="{}"; filename*=UTF-8\'\'{}'.format(
            ascii_name, utf8_part
        )


def _filled_filename(original):
    name = original or "filled.xlsx"
    if name.lower().endswith(".xlsx"):
        return name[:-5] + "_filled.xlsx"
    if name.lower().endswith(".xls"):
        return name[:-4] + "_filled.xlsx"
    return "filled_" + name


def _cleanup_job(job_id):
    job = _fill_jobs.pop(job_id, None)
    if not job:
        return
    for key in ("in_path", "out_path"):
        path = job.get(key)
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass


def _purge_old_jobs():
    now = time.time()
    for jid in list(_fill_jobs.keys()):
        if now - _fill_jobs[jid].get("created_at", now) > _JOB_TTL:
            _cleanup_job(jid)


async def _run_fill_job(job_id, in_path, original_name):
    job = _fill_jobs.get(job_id)
    if not job:
        return
    out_path = None
    try:
        logger.info("job %s start: %s", job_id, original_name)
        out_path = await fill_excel(in_path)
        job["status"] = "done"
        job["out_path"] = out_path
        job["out_name"] = _filled_filename(original_name)
        logger.info("job %s done: %s", job_id, out_path)
    except Exception as e:
        logger.exception("job %s failed", job_id)
        job["status"] = "error"
        job["error"] = str(e)
        if out_path and os.path.exists(out_path):
            os.unlink(out_path)
    finally:
        if os.path.exists(in_path):
            os.unlink(in_path)


@app.get("/", response_class=HTMLResponse)
async def index():
    with open(os.path.join(STATIC_DIR, "index.html"), encoding="utf-8") as f:
        return f.read()


@app.post("/api/fill/start")
async def fill_start(file: UploadFile = File(...)):
    """上传后立即返回 job_id，后台填充；避免浏览器长连接 Failed to fetch。"""
    _purge_old_jobs()
    if not file.filename:
        return JSONResponse(status_code=400, content={"error": "请上传文件"})

    suffix = os.path.splitext(file.filename)[1] or ".xlsx"
    tmp_in = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        contents = await file.read()
        tmp_in.write(contents)
        tmp_in.close()
    except Exception as e:
        if os.path.exists(tmp_in.name):
            os.unlink(tmp_in.name)
        return JSONResponse(status_code=500, content={"error": str(e)})

    if "_filled" in (file.filename or "").lower():
        logger.warning("uploaded a _filled file; use original template for best results")

    job_id = str(uuid.uuid4())
    _fill_jobs[job_id] = {
        "status": "running",
        "error": None,
        "in_path": tmp_in.name,
        "out_path": None,
        "out_name": _filled_filename(file.filename),
        "original_name": file.filename,
        "created_at": time.time(),
    }
    # Python 3.6 无 create_task，用 ensure_future
    asyncio.ensure_future(_run_fill_job(job_id, tmp_in.name, file.filename))
    logger.info("job %s queued: %s (%s bytes)", job_id, file.filename, len(contents))
    return {"job_id": job_id}


@app.get("/api/fill/status/{job_id}")
async def fill_status(job_id: str):
    job = _fill_jobs.get(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": "任务不存在或已过期"})
    payload = {"status": job["status"]}
    if job["status"] == "error":
        payload["error"] = job.get("error") or "填充失败"
    return payload


@app.get("/api/fill/download/{job_id}")
async def fill_download(job_id: str):
    job = _fill_jobs.get(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": "任务不存在或已过期"})
    if job["status"] != "done":
        return JSONResponse(status_code=409, content={"error": "任务尚未完成"})
    out_path = job.get("out_path")
    if not out_path or not os.path.exists(out_path):
        return JSONResponse(status_code=500, content={"error": "结果文件丢失"})
    out_name = job.get("out_name") or "filled.xlsx"
    with open(out_path, "rb") as f:
        payload = f.read()
    _cleanup_job(job_id)
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _content_disposition_attachment(out_name)},
    )


@app.post("/api/fill")
async def fill(file: UploadFile = File(...)):
    """同步填充（脚本/调试用）；浏览器请用 /api/fill/start + 轮询。"""
    if not file.filename:
        return JSONResponse(status_code=400, content={"error": "请上传文件"})

    suffix = os.path.splitext(file.filename)[1] or ".xlsx"
    tmp_in = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    out_path = None
    try:
        contents = await file.read()
        tmp_in.write(contents)
        tmp_in.close()

        if "_filled" in (file.filename or "").lower():
            logger.warning("uploaded a _filled file; use original template for best results")
        logger.info("processing: %s (%s bytes)", file.filename, len(contents))
        out_path = await fill_excel(tmp_in.name)

        os.unlink(tmp_in.name)

        out_name = _filled_filename(file.filename)

        with open(out_path, "rb") as f:
            payload = f.read()
        os.unlink(out_path)

        return Response(
            content=payload,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": _content_disposition_attachment(out_name),
            },
        )
    except Exception as e:
        logger.exception("fill failed")
        if os.path.exists(tmp_in.name):
            os.unlink(tmp_in.name)
        if out_path and os.path.exists(out_path):
            os.unlink(out_path)
        return JSONResponse(status_code=500, content={"error": str(e)})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("UVICORN_RELOAD", "0").strip() not in ("0", "false", "no")
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=reload)
