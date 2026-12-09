"""HTTP API for the frontend.

    uvicorn api.main:app --reload --port 8000

Endpoints
  GET  /api/health
  GET  /api/databases                 configured databases
  GET  /api/databases/{name}/schema   tables, columns, foreign keys
  POST /api/ask                       full trace for one question
  POST /api/ask/stream                the same, as Server-Sent Events, one event per pipeline step
  GET  /api/quota                     free live questions left today for this visitor
  POST /api/keys/check                test a visitor's own provider keys (never stored)
  POST /api/uploads                   upload CSV / Excel / SQLite as a private temporary database
                                      (headers X-Filename, optional X-Upload-Into)
  GET  /api/uploads/{id}              tables of an upload
  DELETE /api/uploads/{id}            delete an upload now

A visitor's own provider keys arrive as X-Provider-Key-Gemini / -Groq / -Openrouter
headers, are passed to the gateway for that request only, and are never stored or logged.
  GET  /api/runs                      eval runs found under runs/
  GET  /api/runs/{name}               summary + per-question records for one run
  GET  /api/runs/{name}/traces/{qid}  full trace of one eval question
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import date
from urllib.parse import unquote
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from t2s.byok import clean_keys, plan_for_keys
from t2s.config import DatabaseSpec, load_config
from t2s.llm import GatewayLLM
from t2s.pipeline import Pipeline, public_trace
from t2s.schema import quote_ident
from t2s.uploads import UploadError, UploadStore

CONFIG_PATH = os.environ.get("T2S_CONFIG", "config.toml")
RUNS_DIR = Path(os.environ.get("T2S_RUNS_DIR", "runs"))
WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"

cfg = load_config(CONFIG_PATH)
state: dict = {}
uploads = UploadStore(Path(os.environ["T2S_UPLOAD_DIR"]) if os.environ.get("T2S_UPLOAD_DIR") else None,
                      ttl_s=cfg.upload_ttl_minutes * 60, max_mb=cfg.upload_max_mb,
                      max_tables=cfg.upload_max_tables, max_rows=cfg.upload_max_rows_per_table,
                      max_active=cfg.upload_max_active, per_ip_per_hour=cfg.upload_per_ip_per_hour)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    llm = GatewayLLM(cfg.gateway_url, cfg.gateway_key, cfg.gateway_timeout_s, cfg.gateway_max_retries,
                     cfg.gateway_requests_per_minute)
    state["llm"] = llm
    state["pipeline"] = Pipeline(cfg, llm)
    sweeper = asyncio.create_task(_sweep_uploads())
    yield
    sweeper.cancel()
    await llm.aclose()


app = FastAPI(title="Verified Text-to-SQL", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=cfg.cors_origins, allow_methods=["*"],
                   allow_headers=["*"])


# --------------------------------------------------------------- rate limit

_hits: dict[str, deque] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    # Hosts like Cloud Run and Render append the address they saw to X-Forwarded-For, so
    # the LAST entry is the real client. Earlier entries come from the client itself and
    # can be faked to dodge the rate limit, so they are ignored.
    fwd = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return fwd[-1] if fwd else (request.client.host if request.client else "?")


def rate_limit(request: Request, limit: int | None = None, bucket: str = "") -> None:
    """Sliding-window limit per IP. Every question costs several LLM calls on your gateway key."""
    limit = cfg.rate_limit_per_minute if limit is None else limit
    if limit <= 0:
        return
    now, q = time.monotonic(), _hits[bucket + _client_ip(request)]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= limit:
        retry = int(60 - (now - q[0])) + 1
        raise HTTPException(429, f"rate limit: {limit} questions per minute",
                            headers={"Retry-After": str(retry)})
    q.append(now)


# Live questions per visitor per day on the site's key. In memory: resets on restart,
# which only ever gives visitors more, never less.
_free: dict[str, tuple[date, int]] = {}


def _free_left(ip: str) -> int | None:
    if cfg.free_questions_per_day <= 0:
        return None
    day, used = _free.get(ip, (date.today(), 0))
    return cfg.free_questions_per_day - (used if day == date.today() else 0)


def _use_free_question(request: Request) -> None:
    ip = _client_ip(request)
    left = _free_left(ip)
    if left is None:
        return
    if left <= 0:
        raise HTTPException(429, {"code": "free_questions_used",
                                  "message": f"You have used your {cfg.free_questions_per_day} free "
                                             "questions for today. Add your own free key to keep going."})
    day, used = _free.get(ip, (date.today(), 0))
    _free[ip] = (date.today(), (used if day == date.today() else 0) + 1)


def _visitor_keys(request: Request) -> dict[str, str]:
    return clean_keys({p: request.headers.get(f"x-provider-key-{p}") for p in ("gemini", "groq", "openrouter")})


def _prepare_run(request: Request) -> tuple[object | None, object | None, bool]:
    """Rate limits, the daily allowance, and (for visitors with keys) their own client and models."""
    keys = _visitor_keys(request)
    if keys:
        rate_limit(request, cfg.own_key_rate_limit_per_minute, bucket="own:")
        return state["llm"].with_provider_keys(keys), plan_for_keys(cfg, set(keys)), True
    rate_limit(request)
    _use_free_question(request)
    return None, None, False


_QUOTA = re.compile(r"own_keys_required|free_flights_used|quota|no_provider_available|429|rate.?limit", re.I)
_BAD_KEY = re.compile(r"\b40[13]\b|invalid|unauthori[sz]ed|api key", re.I)


def _llm_failure(trace: dict, own_keys: bool) -> str | None:
    """'quota' or 'key' when no candidate got an answer from the models, else None."""
    cands = trace.get("candidates") or []
    if not cands or any(c.get("error_kind") != "llm" for c in cands):
        return None
    text = " ".join(str(c.get("error") or "") for c in cands)
    if own_keys and _BAD_KEY.search(text):
        return "key"
    return "quota" if _QUOTA.search(text) else None


# ------------------------------------------------------------------- models

class AskRequest(BaseModel):
    database: str
    question: str = Field(min_length=3, max_length=500)
    evidence: str = Field(default="", max_length=500)


# --------------------------------------------------------------- endpoints

def _listed():
    """Configured databases only: upload ids are private and never listed."""
    return {n: s for n, s in cfg.databases.items() if not UploadStore.is_upload(n)}


@app.api_route("/api/health", methods=["GET", "HEAD"])  # HEAD: uptime monitors
async def health():
    return {"ok": True, "databases": list(_listed())}


@app.get("/api/databases")
async def databases():
    out = []
    for name, spec in _listed().items():
        available = (spec.dialect == "sqlite" and cfg.resolve(spec.path).exists()) or \
                    (spec.dialect == "postgres" and bool(os.environ.get(spec.dsn_env or "")))
        out.append({"name": name, "dialect": spec.dialect, "available": available})
    return out


@app.get("/api/databases/{name}/schema")
async def schema(name: str):
    try:
        ctx = await state["pipeline"].context(name)
    except KeyError:
        raise HTTPException(404, f"unknown database: {name}")
    return ctx.schema.to_dict()


def _cell(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    if isinstance(v, str) and len(v) > 80:
        return v[:77] + "..."
    return v if v is None or isinstance(v, (int, float, str, bool)) else str(v)


@app.get("/api/databases/{name}/preview")
async def preview(name: str, request: Request, rows: int = 5):
    """Tables, columns and a few rows, so a visitor can see what they can ask about."""
    rate_limit(request, 30, bucket="preview:")
    _check_db(name)
    try:
        ctx = await state["pipeline"].context(name)
    except KeyError:
        raise HTTPException(404, f"unknown database: {name}")
    n = max(1, min(int(rows), 10))
    out = ctx.schema.to_dict()
    for t in out["tables"]:
        try:
            rs = await asyncio.to_thread(ctx.executor.run, f"SELECT * FROM {quote_ident(t['name'])} LIMIT {n}")
            t["sample"] = {"columns": rs.columns, "rows": [[_cell(v) for v in r] for r in rs.rows]}
        except Exception:
            t["sample"] = None
    return out


@app.post("/api/ask")
async def ask(req: AskRequest, request: Request):
    _check_db(req.database)
    llm, run_cfg, own = _prepare_run(request)
    trace = await state["pipeline"].ask(req.database, req.question, req.evidence, llm=llm, cfg=run_cfg)
    out = json.loads(json.dumps(public_trace(trace), default=str))
    out["llm_failure"] = _llm_failure(out, own)
    return out


@app.post("/api/ask/stream")
async def ask_stream(req: AskRequest, request: Request):
    _check_db(req.database)
    llm, run_cfg, own = _prepare_run(request)
    queue: asyncio.Queue = asyncio.Queue()

    async def on_event(kind: str, data: dict):
        await queue.put((kind, data))

    async def run():
        try:
            trace = await state["pipeline"].ask(req.database, req.question, req.evidence, on_event,
                                                llm=llm, cfg=run_cfg)
            out = json.loads(json.dumps(public_trace(trace), default=str))
            failure = _llm_failure(out, own)
            if failure:
                await queue.put(("llm_failure", {"kind": failure, "own_keys": own}))
            await queue.put(("trace", out))
        except Exception as e:
            await queue.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            await queue.put(None)

    async def events():
        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                kind, data = item
                yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
        finally:
            if not task.done():  # client disconnected: stop spending LLM calls
                task.cancel()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs")
async def runs():
    out = []
    if RUNS_DIR.is_dir():
        for d in sorted(RUNS_DIR.iterdir()):
            s = d / "summary.json"
            if s.exists():
                summary = json.loads(s.read_text())
                out.append({"name": d.name, "headline": summary["headline"],
                            "modified": s.stat().st_mtime})
    return sorted(out, key=lambda r: -r["modified"])


@app.get("/api/runs/{name}")
async def run_detail(name: str):
    d = _run_dir(name)
    summary = json.loads((d / "summary.json").read_text())
    records = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l.strip()]
    ablation = (d / "ablation.md").read_text() if (d / "ablation.md").exists() else None
    return {"name": name, "summary": summary, "records": records, "ablation": ablation}


@app.get("/api/runs/{name}/traces/{qid}")
async def run_trace(name: str, qid: int):
    d = _run_dir(name)
    path = d / "traces.jsonl"
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                t = json.loads(line)
                if t.get("question_id") == qid:
                    return t
    raise HTTPException(404, "trace not found")


def _check_db(name: str):
    if UploadStore.is_upload(name) and uploads.get(name) is None:
        raise HTTPException(404, {"code": "upload_expired",
                                  "message": "Your uploaded data has expired. Upload it again."})
    if name not in cfg.databases:
        raise HTTPException(404, f"unknown database: {name}")


# ------------------------------------------------------- quota, keys, uploads

@app.get("/api/quota")
async def quota(request: Request):
    return {"free_per_day": cfg.free_questions_per_day or None,
            "free_left": _free_left(_client_ip(request)),
            "own_key_per_minute": cfg.own_key_rate_limit_per_minute,
            "upload_max_mb": cfg.upload_max_mb, "upload_ttl_minutes": cfg.upload_ttl_minutes}


class KeysRequest(BaseModel):
    gemini: str = Field(default="", max_length=300)
    groq: str = Field(default="", max_length=300)
    openrouter: str = Field(default="", max_length=300)


@app.post("/api/keys/check")
async def check_keys(req: KeysRequest, request: Request):
    rate_limit(request, 6, bucket="keys:")
    keys = clean_keys(req.model_dump())
    if not keys:
        raise HTTPException(400, {"code": "no_keys", "message": "That doesn't look like a key. Copy it again and paste the whole thing."})
    try:
        results = await state["llm"].check_provider_keys(keys)
    except Exception:
        raise HTTPException(502, {"code": "gateway_unavailable",
                                  "message": "Couldn't reach the AI service to test the key. Try again in a minute."})
    return {"results": {p: results.get(p) for p in keys}}


@app.post("/api/uploads")
async def upload(request: Request):
    # File name and target upload come in headers, not the URL, so they stay out of access logs.
    filename = unquote(request.headers.get("x-filename") or "data.csv")
    into = request.headers.get("x-upload-into") or None
    limit = int(cfg.upload_max_mb * 1024 * 1024)
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, {"code": "too_large", "message": f"Files can be at most {cfg.upload_max_mb:g} MB."})
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, {"code": "too_large", "message": f"Files can be at most {cfg.upload_max_mb:g} MB."})
        chunks.append(chunk)
    try:
        up = await asyncio.to_thread(uploads.add, b"".join(chunks), Path(filename).name[:120],
                                     _client_ip(request), into)
    except UploadError as e:
        raise HTTPException(400, {"code": "bad_upload", "message": str(e)})
    cfg.databases[up.id] = DatabaseSpec(name=up.id, dialect="sqlite", path=str(up.path))
    state["pipeline"].forget(up.id)  # tables may have been added to an earlier upload
    return up.public()


@app.get("/api/uploads/{upload_id}")
async def upload_info(upload_id: str):
    up = uploads.get(upload_id)
    if up is None:
        raise HTTPException(404, {"code": "upload_expired", "message": "This upload has expired."})
    return up.public()


@app.delete("/api/uploads/{upload_id}")
async def upload_delete(upload_id: str):
    _drop_upload(upload_id)
    return {"ok": True}


def _drop_upload(upload_id: str) -> None:
    if not UploadStore.is_upload(upload_id):
        return
    uploads.remove(upload_id)
    cfg.databases.pop(upload_id, None)
    if "pipeline" in state:
        state["pipeline"].forget(upload_id)


async def _sweep_uploads():
    """Every minute: delete expired uploads and forget per-visitor counters nobody needs."""
    while True:
        await asyncio.sleep(60)
        for upload_id in uploads.expired():
            _drop_upload(upload_id)
        today, now = date.today(), time.monotonic()
        for ip in [ip for ip, (day, _) in _free.items() if day != today]:
            del _free[ip]
        for k in [k for k, q in _hits.items() if not q or now - q[-1] > 60]:
            del _hits[k]
        uploads.prune_recent()


def _run_dir(name: str) -> Path:
    d = (RUNS_DIR / name).resolve()
    if RUNS_DIR.resolve() not in d.parents or not (d / "summary.json").exists():
        raise HTTPException(404, "run not found")
    return d


# Serve the built frontend (web/dist) from the same origin in production.
if WEB_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])  # HEAD: uptime monitors
    async def spa(path: str):
        f = (WEB_DIST / path).resolve()
        inside = WEB_DIST.resolve() in f.parents
        return FileResponse(f if path and inside and f.is_file() else WEB_DIST / "index.html")
