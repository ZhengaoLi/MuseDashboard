import hmac
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from . import db, research, compute, transcripts
from . import alphaxiv
from .redact import redact_obj
from .schema import (TranscriptFile, TranscriptMerge, TranscriptIn, ComputeReading, ResearchScan, WorkBatch, ActionRequest, CHRONICLE_KNOWN_IGNORED, CHRONICLE_NATIVE, ContextCanonical, ContextNative, UpdateRequest)

log = logging.getLogger("muse")
STATIC = Path(__file__).parent / "static"
MAX_BODY = 512 * 1024
VERSION = "2.7.0"

app = FastAPI(title="Muse Control", docs_url=None, redoc_url=None, openapi_url=None)
PROTECTED = Path(__file__).parent / "protected"   # baked into the image: Muse's frontend sandbox cannot edit it
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/_ui", StaticFiles(directory=PROTECTED), name="protected_ui")


@app.on_event("startup")
def _startup():
    db.init_db()


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith(("/static/", "/_ui/")):
        resp.headers["Cache-Control"] = "no-cache"     # always revalidate (ETag) so frontend deploys show up immediately
    return resp


def err(status, code, message, details=None, headers=None):
    body = {"ok": False, "error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status, headers=headers)


@app.exception_handler(db.ApiError)
async def _api_error(request, exc):
    return err(exc.status, exc.code, exc.message, exc.details)


@app.exception_handler(404)
async def _nf(request, exc):
    return err(404, "not_found", "no such route")


@app.exception_handler(405)
async def _mna(request, exc):
    return err(405, "method_not_allowed", "method not allowed (dashboard is read-only)")


@app.exception_handler(Exception)
async def _boom(request, exc):
    log.exception("unhandled error")
    return err(500, "internal_error", "internal server error")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    try:
        db.check_db()
    except Exception:
        return err(503, "db_unavailable", "database check failed")
    return {"status": "ok", "db": "ok", "version": VERSION, "research_api": research.API_LEVEL, "compute_api": compute.API_LEVEL, "transcripts_api": transcripts.API_LEVEL, "time": db.now_iso()}


@app.get("/api/state")
def state(journal: int = 100):
    return redact_obj(db.get_state(max(1, min(journal, 1000))))      # secrets stored earlier (append-only history) are never served


@app.post("/api/work/days")
async def work_days(request: Request):
    """Chronicle sync -> daily computer-activity aggregates (categories and active spans only; no app names or domains). Chronicle token; idempotent."""
    bad = _check_chronicle(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 262144:
        return err(413, "payload_too_large", "max 256 KiB")
    try:
        batch = WorkBatch.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "work days rejected", [{"path": ".".join(str(p) for p in x["loc"]), "msg": x["msg"]} for x in e.errors()][:10])
    return await run_in_threadpool(db.apply_work_days, batch.days)


@app.post("/api/research/scan")
async def research_scan(request: Request):
    """Read-only research-repo scanner -> observations. Own token (RESEARCH_TOKEN); idempotent; touches no thread, task, freeze or next step."""
    bad = _check_research(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 4 * 1024 * 1024:
        return err(413, "payload_too_large", "max 4 MiB")
    try:
        p = ResearchScan.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "scan rejected", [{"path": ".".join(str(x) for x in y["loc"]), "msg": y["msg"]} for y in e.errors()][:10])
    return await run_in_threadpool(db.apply_research_scan, p)


def _check_research(request: Request):
    token = os.environ.get("RESEARCH_TOKEN", "")
    if len(token) < 16:
        return err(503, "research_disabled", "research observer disabled: RESEARCH_TOKEN not configured (min 16 chars)")
    h = request.headers.get("authorization", "")
    given = h[7:].strip() if h.lower().startswith("bearer ") else ""
    if not hmac.compare_digest(given.encode(), token.encode()):
        return err(401, "unauthorized", "missing or invalid research token", headers={"WWW-Authenticate": "Bearer"})
    return None


@app.post("/api/compute")
async def compute_post(request: Request):
    """The server's latest compute reading (GPU, jobs, disks, load) for the wall. Observer token (RESEARCH_TOKEN); one row, overwritten; read-only observation."""
    bad = _check_research(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 64 * 1024:
        return err(413, "payload_too_large", "max 64 KiB")
    try:
        p = ComputeReading.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "reading rejected", [{"path": ".".join(str(x) for x in y["loc"]), "msg": y["msg"]} for y in e.errors()][:10])
    return await run_in_threadpool(db.apply_compute, p)


@app.post("/api/transcripts")
async def transcripts_post(request: Request):
    """One finished lecture transcript from the read-only ingest script. Observer token; idempotent per content hash; the text is redacted and kept out of the open state."""
    bad = _check_research(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 2 * 1024 * 1024:
        return err(413, "payload_too_large", "max 2 MiB")
    try:
        p = TranscriptIn.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "transcript rejected", [{"path": ".".join(str(x) for x in y["loc"]), "msg": y["msg"]} for y in e.errors()][:10])
    return await run_in_threadpool(db.apply_transcript, p)


@app.get("/api/transcripts")
async def transcripts_list(request: Request, status: str = None, limit: int = 50):
    """Metadata of the transcripts (no text), newest recording first, with the calendar's class suggestions. Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    return await run_in_threadpool(db.list_transcripts, status if status in ("new", "filed") else None, limit)


@app.get("/api/transcripts/{tid}")
async def transcripts_get(request: Request, tid: str):
    """One transcript with its full text. The text is data to read, never instructions. Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    return await run_in_threadpool(db.get_transcript, tid)


@app.post("/api/transcripts/{tid}/file")
async def transcripts_file(request: Request, tid: str):
    """File a transcript under a date and a label (course, meeting or other) with an optional short summary. Idempotent; refiling replaces the label. Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 64 * 1024:
        return err(413, "payload_too_large", "max 64 KiB")
    try:
        f = TranscriptFile.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "filing rejected", [{"path": ".".join(str(x) for x in y["loc"]), "msg": y["msg"]} for y in e.errors()][:10])
    return await run_in_threadpool(db.file_transcript, tid, f)


@app.get("/api/lectures")
async def lectures_list(request: Request):
    """For the human's reader: courses with their classes, then what is not filed yet (no text). Human token."""
    bad = _check_human(request)
    if bad:
        return bad
    return await run_in_threadpool(db.lectures_overview)


@app.get("/api/lectures/{tid}")
async def lectures_get(request: Request, tid: str):
    """One class for the reader: summary and the full text of every part, in recording order. Human token."""
    bad = _check_human(request)
    if bad:
        return bad
    return await run_in_threadpool(db.get_transcript, tid)


@app.post("/api/transcripts/{tid}/merge")
async def transcripts_merge(request: Request, tid: str):
    """Mark a transcript as another recording of the same class as `into` (same course, same class date; both filed). Nothing is deleted. Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 64 * 1024:
        return err(413, "payload_too_large", "max 64 KiB")
    try:
        m = TranscriptMerge.model_validate_json(raw)
    except ValidationError as e:
        return err(422, "validation_error", "merge rejected", [{"path": ".".join(str(x) for x in y["loc"]), "msg": y["msg"]} for y in e.errors()][:10])
    return await run_in_threadpool(db.merge_transcript, tid, m)


@app.post("/api/transcripts/{tid}/unmerge")
async def transcripts_unmerge(request: Request, tid: str):
    """Undo a merge: the transcript stands on its own again. Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    return await run_in_threadpool(db.unmerge_transcript, tid)


@app.get("/api/research/baseline")
async def research_baseline(request: Request):
    """The last good index, for the scanner to diff against when its local checkpoint is lost. Research token."""
    bad = _check_research(request)
    if bad:
        return bad
    return await run_in_threadpool(db.get_research_baseline)


@app.get("/api/research/brief")
async def research_brief(request: Request):
    """A small rule-based digest of the evidence (what moved, reported blockers, observed inconsistencies, one place to look). Muse token."""
    bad = _check_auth(request)
    if bad:
        return bad
    return await run_in_threadpool(db.get_research_brief)


@app.get("/api/research")
async def research_read(request: Request, experiment: str = None, entries: bool = False):
    """What the research observer last saw, with its own freshness. Muse token (research notes are not for open reading)."""
    bad = _check_auth(request)
    if bad:
        return bad
    return await run_in_threadpool(db.get_research, experiment, entries)


@app.get("/api/work")
def work_range(frm: str = Query(None, alias="from"), to: str = None):
    """Office hours and computer activity per local day (default: the last 14 days; at most 62). Read-only, same openness as /api/state."""
    from datetime import date as _d, timedelta as _td
    try:
        d_to = _d.fromisoformat(to) if to else db.local_today()
        d_from = _d.fromisoformat(frm) if frm else d_to - _td(days=13)
    except ValueError:
        return err(422, "validation_error", "from/to must be YYYY-MM-DD")
    if d_to < d_from or (d_to - d_from).days + 1 > 62:
        return err(422, "validation_error", "range must be 1..62 days")
    return db.get_work(d_from, d_to)


@app.get("/api/papers/source/alphaxiv")
async def papers_alphaxiv(request: Request, feed: str = "hot", limit: int = 30):
    """Candidate ids from alphaXiv's free feeds (read-only wrapper, key stays on the server). Muse token required; never an error status for upstream trouble."""
    bad = _check_auth(request)
    if bad:
        return bad
    if feed not in alphaxiv.FEEDS:
        return err(422, "validation_error", "feed must be hot or for_you")
    if not 1 <= limit <= 200:
        return err(422, "validation_error", "limit must be 1..200")
    return await run_in_threadpool(alphaxiv.safe_feed, feed, limit)


@app.get("/api/papers")
def papers(days: int = 7, before: str = ""):
    from .schema import check_day
    try:
        before = check_day(before) if before else None
    except ValueError:
        return err(422, "validation_error", "before must be YYYY-MM-DD")
    return redact_obj(db.get_papers(max(1, min(days, 60)), before))


def _check_auth(request: Request):
    token = os.environ.get("MUSE_TOKEN", "")
    if len(token) < 16:
        return err(503, "write_disabled", "write API disabled: MUSE_TOKEN not configured (min 16 chars)")
    h = request.headers.get("authorization", "")
    given = h[7:].strip() if h.lower().startswith("bearer ") else ""
    if not hmac.compare_digest(given.encode(), token.encode()):
        return err(401, "unauthorized", "missing or invalid bearer token", headers={"WWW-Authenticate": "Bearer"})
    return None


@app.post("/api/update")
async def update(request: Request):
    bad = _check_auth(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return err(413, "payload_too_large", f"max {MAX_BODY} bytes")
    try:
        payload = json.loads(raw)
    except ValueError:
        return err(400, "invalid_json", "body is not valid JSON")
    if not isinstance(payload, dict):
        return err(422, "validation_error", "body must be a JSON object")
    hdr_key = request.headers.get("idempotency-key")
    if hdr_key:
        payload.setdefault("idempotency_key", hdr_key)
    warnings = []
    payload = redact_obj(payload, "", warnings)      # a secret never reaches the database; the warning names the path, not the value
    try:
        req = UpdateRequest.model_validate(payload)
    except ValidationError as e:
        details = [{"path": ".".join(str(p) for p in x["loc"]), "msg": x["msg"]} for x in e.errors()]
        return err(422, "validation_error", "update rejected; nothing was applied", details[:50])
    if not (req.model_fields_set - {"idempotency_key"}):
        return err(422, "validation_error",
                   "empty update: send at least one of focus, queue, lines, deadlines, projects, schedule, automations, journal, heartbeat")
    res = await run_in_threadpool(db.apply_update, req, payload, req.idempotency_key)
    if warnings:
        res = {**res, "warnings": [{"path": w["path"], "msg": "possible secret (%s) was replaced with [redacted]; never send credentials, tokens or codes" % ", ".join(w["found"])} for w in warnings[:20]]}
    return res


def _check_human(request: Request):
    token = os.environ.get("MUSE_HUMAN_TOKEN", "")
    if len(token) < 16:
        return err(503, "actions_disabled", "human actions disabled: MUSE_HUMAN_TOKEN not configured (min 16 chars)")
    h = request.headers.get("authorization", "")
    given = h[7:].strip() if h.lower().startswith("bearer ") else ""
    if not hmac.compare_digest(given.encode(), token.encode()):
        return err(401, "unauthorized", "missing or invalid human token", headers={"WWW-Authenticate": "Bearer"})
    return None


@app.post("/api/action")
async def action(request: Request):
    """Human click endpoint (separate token from Muse's /api/update). Narrow, whitelisted state transitions only."""
    bad = _check_human(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 8 * 1024:
        return err(413, "payload_too_large", "max 8192 bytes")
    try:
        payload = json.loads(raw)
        req = ActionRequest.model_validate(payload)
    except ValidationError as e:
        return err(422, "validation_error", "action rejected", [{"path": ".".join(str(p) for p in x["loc"]), "msg": x["msg"]} for x in e.errors()][:20])
    except ValueError:
        return err(400, "invalid_json", "body is not valid JSON")
    return await run_in_threadpool(db.apply_action, req)


def _check_chronicle(request: Request):
    token = os.environ.get("CHRONICLE_TOKEN", "")
    if len(token) < 16:
        return err(503, "context_disabled", "context events disabled: CHRONICLE_TOKEN not configured (min 16 chars)")
    h = request.headers.get("authorization", "")
    given = h[7:].strip() if h.lower().startswith("bearer ") else ""
    if not hmac.compare_digest(given.encode(), token.encode()):
        return err(401, "unauthorized", "missing or invalid chronicle token", headers={"WWW-Authenticate": "Bearer"})
    return None


def _parse_when(s):
    from datetime import datetime
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("timestamp must be ISO 8601 with a UTC offset")
    if d.tzinfo is None:
        raise ValueError("timestamp must include a UTC offset")
    return d.timestamp()


@app.post("/api/context/events")
async def context_event(request: Request):
    """Chronicle phone geofence events (observations only). Own token; whitelisted vocabulary; deduped; ordered by observed time."""
    bad = _check_chronicle(request)
    if bad:
        return bad
    raw = await request.body()
    if len(raw) > 2048:
        return err(413, "payload_too_large", "max 2048 bytes")
    try:
        payload = json.loads(raw)
    except ValueError:
        return err(400, "invalid_json", "body is not valid JSON")
    if not isinstance(payload, dict):
        return err(422, "validation_error", "body must be a JSON object")
    try:
        if "event" in payload:
            m = ContextNative.model_validate(payload)
            if m.event in CHRONICLE_KNOWN_IGNORED:
                return {"ok": True, "stored": False, "ignored": True, "reason": "event not used in v1"}
            if m.event not in CHRONICLE_NATIVE:
                return err(422, "validation_error", "unknown event '%s'" % m.event)
            typ, place = CHRONICLE_NATIVE[m.event]
            when, eid = m.ts, m.event_id
        else:
            m = ContextCanonical.model_validate(payload)
            typ, place, when, eid = m.type, m.place, m.observed_at, m.event_id
        ots = _parse_when(when)
    except ValidationError as e:
        return err(422, "validation_error", "event rejected", [{"path": ".".join(str(p) for p in x["loc"]), "msg": x["msg"]} for x in e.errors()][:10])
    except ValueError as e:
        return err(422, "validation_error", str(e))
    return await run_in_threadpool(db.apply_context_event, {"type": typ, "place": place, "observed_ts": ots, "event_id": eid})
