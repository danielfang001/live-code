"""HTTP + WebSocket server. Run: uv run uvicorn server.main:app --port 8765"""

import asyncio
import json
import logging
from pathlib import Path

import re
import shutil

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import codenav, library, planner, variants, workspace
from .session import Session

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("livecode")

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
SESSIONS_DIR = ROOT / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

app = FastAPI()
app.mount("/static", StaticFiles(directory=WEB), name="static")
SESSIONS: dict[str, Session] = {}


class NewSession(BaseModel):
    prompt: str
    company: str = ""
    role: str = ""
    research: bool = True
    duration: int = 45
    format: str = "auto"         # auto | coding | codebase | ai | notebook
    systems: bool = False        # codebase: include concurrency and systems topics (threads, futures, subprocesses, graphs)
    style: str = "neutral"       # friendly | neutral | tough
    proactivity: str = "normal"  # low | normal | high
    plan_file: str | None = None  # path to a saved plan.json to replay

MAX_UPLOAD = 15 * 1024 * 1024


@app.get("/")
async def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


@app.post("/api/sessions")
async def create_session(body: NewSession):
    return await _create(body, [])


@app.post("/api/sessions/upload")
async def create_session_upload(config: str = Form(...), files: list[UploadFile] = File(default=[])):
    body = NewSession.model_validate_json(config)
    return await _create(body, files)


async def _create(body: NewSession, uploads: list[UploadFile]):
    if not body.prompt.strip() and not uploads:
        raise HTTPException(400, "Describe the interview or attach a file")
    config = body.model_dump()
    if not config["prompt"].strip():
        config["prompt"] = "See the attached materials."
    config["duration"] = max(10, min(180, int(config["duration"])))
    s = Session(SESSIONS_DIR, config)
    saved = []
    for up in uploads:
        data = await up.read()
        if not data:
            continue
        if len(data) > MAX_UPLOAD:
            raise HTTPException(400, f"{up.filename} is over 15 MB")
        name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(up.filename or "file").name).strip() or "file"
        s.inputs_dir.mkdir(parents=True, exist_ok=True)
        (s.inputs_dir / name).write_bytes(data)
        saved.append(name)
    config["attachments"] = saved
    SESSIONS[s.id] = s
    asyncio.create_task(s.prepare())
    return {"id": s.id}


@app.post("/api/sessions/{sid}/again")
async def again(sid: str):
    old = SESSIONS.get(sid)
    if not old or not old.plan:
        raise HTTPException(404, "session not found")
    pid = old.config.get("library_id")
    if pid and library.get_meta(pid):
        return start_from_library(pid, {k: old.config[k] for k in ("duration", "style", "proactivity")})
    plan_path = old.dir / "plan.json"
    plan_path.write_text(json.dumps(old.plan))
    return _start_replay(str(plan_path), {**old.config}, inputs=old.inputs_dir)


def _start_replay(plan_file: str, config: dict, inputs: Path | None = None) -> dict:
    config = {**config, "plan_file": plan_file}
    s = Session(SESSIONS_DIR, config)
    if inputs and inputs.exists():
        shutil.copytree(inputs, s.inputs_dir)
    SESSIONS[s.id] = s
    asyncio.create_task(s.prepare())
    return {"id": s.id}


class LibraryStart(BaseModel):
    duration: int | None = None
    style: str = "neutral"
    proactivity: str = "normal"


def start_from_library(pid: str, opts: dict) -> dict:
    meta = library.get_meta(pid)
    if not meta:
        raise HTTPException(404, "problem not found")
    config = {
        "prompt": meta["prompt"], "company": meta["company"], "role": meta["role"], "research": False,
        "format": meta["format"], "attachments": meta.get("attachments", []),
        "duration": max(10, min(180, int(opts.get("duration") or meta["duration"]))),
        "style": opts.get("style", "neutral"), "proactivity": opts.get("proactivity", "normal"),
        "library_id": pid,
    }
    return _start_replay(str(library.plan_path(pid)), config)


def _origin_session(pid: str) -> Path | None:
    """The session that first generated a saved problem (for problems saved before requests were stored)."""
    for f in sorted(SESSIONS_DIR.glob("*/session.json")):
        try:
            cfg = json.loads(f.read_text()).get("config") or {}
        except (json.JSONDecodeError, OSError):
            continue
        if cfg.get("library_id") == pid and not cfg.get("plan_file"):
            return f.parent
    return None


class VariantStart(LibraryStart):
    similarity: str = "balanced"   # close | balanced | different
    weak_spots: bool = True        # include a stage that drills a weak spot from earlier reports
    notes: str = ""                # anything specific the candidate wants this time
    stale_days: int = 7            # earlier problems untouched this long may be tested again
    systems: bool | None = None    # concurrency and systems topics; None keeps what the original request had


@app.post("/api/library/{pid}/variant")
async def library_variant(pid: str, body: VariantStart):
    """A different problem from the same request as a saved one."""
    try:
        meta = library.get_meta(pid)
    except ValueError:
        meta = None
    if not meta:
        raise HTTPException(404, "problem not found")
    origin = None if meta.get("request") else _origin_session(pid)
    req = meta.get("request")
    if not req:
        cfg = json.loads((origin / "session.json").read_text())["config"] if origin else {}
        req = {
            "prompt": cfg.get("prompt", meta["prompt"]), "company": cfg.get("company", meta["company"]),
            "role": cfg.get("role", meta["role"]), "research": cfg.get("research", True),
            "format": cfg.get("format", "auto"), "duration": cfg.get("duration", meta["duration"]),
        }
    family = meta.get("family") or pid
    variant = variants.gather(pid)
    variant["options"] = {
        "similarity": body.similarity if body.similarity in variants.MODES else "balanced",
        "weak_spots": body.weak_spots, "notes": body.notes[:1000],
        "stale_days": max(0, min(3650, body.stale_days)),
    }
    prior_research = next((p["research"] for p in reversed(variant["priors"]) if p.get("research")), None)
    for p in variant["priors"]:
        p.pop("research", None)  # passed once, as prior_research
    fmt = req.get("format") or "auto"
    config = {
        "prompt": req["prompt"], "company": req.get("company") or "", "role": req.get("role") or "",
        "research": bool(req.get("research", True)),
        # Keep the same kind of interview as the original unless the user had picked one.
        "format": fmt if fmt != "auto" else meta["format"],
        "duration": max(10, min(180, int(body.duration or req.get("duration") or meta["duration"]))),
        "style": body.style, "proactivity": body.proactivity,
        "family": family, "variant_of": pid, "variant": variant,
        "prior_research": prior_research if req.get("research", True) else None,
        "systems": bool(req.get("systems") or meta.get("systems")) if body.systems is None else body.systems,
        "attachments": meta.get("attachments", []),
    }
    s = Session(SESSIONS_DIR, config)
    src = library.inputs_dir(pid)
    if not src.exists() and (origin or _origin_session(pid)):
        src = (origin or _origin_session(pid)) / "inputs"
    if src.exists():
        shutil.copytree(src, s.inputs_dir)
    SESSIONS[s.id] = s
    asyncio.create_task(s.prepare())
    return {"id": s.id}


@app.get("/api/reports/{name}")
async def past_report(name: str):
    """The end-of-interview feedback page for a finished interview, read back from its saved folder."""
    if not re.fullmatch(r"[\w-]+", name):
        raise HTTPException(404, "not found")
    path = SESSIONS_DIR / name / "session.json"
    if not path.exists():
        raise HTTPException(404, "not found")
    data = json.loads(path.read_text())
    plan = data.get("plan") or {}
    config = data.get("config") or {}
    return {
        "title": plan.get("title") or "Interview",
        "report": data.get("report"),
        "transcript": data.get("transcript") or [],
        "dir": str(SESSIONS_DIR / name),
        "library_id": config.get("library_id"),
        "duration": config.get("duration"),
        "started_at": data.get("started_at"),
        "ended_at": data.get("ended_at"),
    }


@app.get("/api/library")
async def library_list():
    return library.list_all()


@app.post("/api/library/{pid}/start")
async def library_start(pid: str, body: LibraryStart):
    return start_from_library(pid, body.model_dump())


@app.delete("/api/library/{pid}")
async def library_delete(pid: str):
    try:
        ok = library.delete(pid)
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(404, "problem not found")
    return {"ok": True}


@app.post("/api/sessions/{sid}/retry")
async def retry(sid: str):
    old = SESSIONS.get(sid)
    if not old:
        raise HTTPException(404, "session not found")
    config = {k: v for k, v in old.config.items() if k != "plan_file"}
    s = Session(SESSIONS_DIR, config)
    if old.inputs_dir.exists():
        shutil.copytree(old.inputs_dir, s.inputs_dir)
    SESSIONS[s.id] = s
    asyncio.create_task(s.prepare())
    return {"id": s.id}


class Regenerate(BaseModel):
    notes: str = ""
    remove_rejected: bool = True
    keep_project: bool = False  # codebase: keep the starting project, write new tickets and bugs


@app.post("/api/sessions/{sid}/regenerate")
async def regenerate(sid: str, body: Regenerate):
    """The candidate saw the problem in the lobby and wants a different one, optionally saying why.
    Same request and settings; the rejected draft and the comment go to the writer so it isn't repeated."""
    old = SESSIONS.get(sid)
    if not old or not old.plan:
        raise HTTPException(404, "session not found")
    if old.status == "live":
        raise HTTPException(400, "the interview already started")
    plan = old.plan
    notes = body.notes.strip()[:2000]
    rejected = {
        "title": plan["title"],
        "overview": plan.get("overview", "")[:1500],
        "stages": [{"title": st["title"], "prompt": st["prompt_markdown"][:900]} for st in plan["stages"]],
        "identifiers": sorted(variants._identifiers(plan))[:150],
        "notes": notes,
    }
    config = {k: v for k, v in old.config.items() if k not in ("plan_file", "library_id")}
    config["regen"] = list(old.config.get("regen") or []) + [rejected]
    if plan.get("research"):
        config["prior_research"] = plan["research"]  # don't redo the web research
    config.pop("keep_project", None)
    if body.keep_project and plan["format"] == "codebase" and plan.get("files"):
        config["format"] = "ai" if plan.get("ai_assist") else "codebase"
        config["keep_project"] = planner.keep_project_info(plan)
    pid = old.config.get("library_id")
    meta = library.get_meta(pid) if pid else None
    removing = bool(body.remove_rejected and meta and not old.config.get("plan_file") and not meta.get("attempts"))
    if meta:
        # Keep it in the same group in Your problems (unless the rejected one was the group's only member).
        fam = meta.get("family") or pid
        config["family"] = None if removing and fam == pid else fam
        config["variant_of"] = meta.get("variant_of") if removing else (meta.get("variant_of") or pid)
    if config.get("variant"):
        v = {**config["variant"]}
        v["priors"] = list(v.get("priors") or []) + [{
            "id": "rejected", "made_days_ago": 0, "last_practiced_days_ago": None,
            "title": plan["title"] + " (just generated and REJECTED by the candidate)",
            "format": plan["format"], "interviewer_name": plan.get("interviewer_name", ""),
            "overview": rejected["overview"], "files": [f["path"] for f in plan.get("files", [])],
            "stages": [{"kind": st.get("kind", ""), "title": st["title"], "prompt": st["prompt_markdown"][:900]} for st in plan["stages"]],
            "identifiers": rejected["identifiers"], "attempts": [], "research": None,
        }]
        if notes:
            opts = {**(v.get("options") or {})}
            opts["notes"] = ((opts.get("notes") or "").strip() + "\n" + notes).strip()
            v["options"] = opts
        config["variant"] = v
    # Drop the rejected problem from Your problems if this session made it and nobody practiced it.
    if removing:
        try:
            library.delete(pid)
        except Exception:
            log.exception("couldn't remove rejected problem")
    s = Session(SESSIONS_DIR, config)
    if old.inputs_dir.exists():
        shutil.copytree(old.inputs_dir, s.inputs_dir)
    SESSIONS[s.id] = s
    asyncio.create_task(s.prepare())
    return {"id": s.id}


@app.get("/api/sessions/{sid}/preview")
async def preview_file(sid: str, path: str):
    s = SESSIONS.get(sid)
    if not s:
        raise HTTPException(404, "session not found")
    return await asyncio.to_thread(workspace.preview, s.workdir, path)


class NavRequest(BaseModel):
    action: str                # definition | references | hover | complete
    path: str | None = None    # file being edited; None for a notebook cell
    source: str
    before: str = ""           # notebook cell: the cells above it, so names defined there are known
    line: int                  # 1-based
    column: int                # 0-based


@app.post("/api/sessions/{sid}/nav")
async def code_nav(sid: str, body: NavRequest):
    s = SESSIONS.get(sid)
    if not s or not s.plan:
        raise HTTPException(404, "session not found")
    if body.action == "complete" and s.fmt == "notebook" and not body.path:
        # A notebook cell: the kernel knows what's really in memory (a DataFrame's columns and methods).
        lines = body.source.split("\n")
        ln = max(1, min(body.line, len(lines)))
        pos = sum(len(l) + 1 for l in lines[:ln - 1]) + min(body.column, len(lines[ln - 1]))
        got = await s.kernel.complete(body.source, pos) if s.kernel else None
        if got and got.get("status") == "ok" and got.get("matches"):
            types = {m["text"]: m.get("type") for m in (got.get("metadata") or {}).get("_jupyter_types_experimental", [])}
            rep = pos - got.get("cursor_start", pos)
            return {"items": [{"label": m, "type": types.get(m) or "", "replace": rep} for m in got["matches"][:300]]}
        # Kernel busy or nothing run yet: read the code instead, with the cells above in front.
        if body.before:
            pre = body.before.rstrip("\n") + "\n"
            body = body.model_copy(update={"source": pre + body.source, "line": body.line + pre.count("\n")})
    if s.fmt == "codebase":
        files = dict(s.files)
        if body.path:
            files[body.path] = body.source
        root, mirror = s.workdir / "nav", files
    elif s.fmt == "notebook":
        root, mirror = s.workdir, None
    else:
        root, mirror = s.workdir / "nav", {"solution.py": body.source}
    return await asyncio.to_thread(codenav.nav, root, mirror, body.action, body.path or ("solution.py" if s.fmt == "coding" else None), body.source, body.line, body.column)


# ------------------------------------------------------------------ saved practice (save and exit, resume)

def _session_dir(sid: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{6,16}", sid):
        return None
    return next(iter(sorted(SESSIONS_DIR.glob(f"*-{sid}"))), None)


@app.get("/api/saved")
async def saved_list():
    """Practice sessions saved with Save and exit, newest first."""
    out = []
    for f in SESSIONS_DIR.glob("*/session.json"):
        try:
            d = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        r = d.get("resume") or {}
        if r.get("status") != "saved" or not d.get("plan"):
            continue
        sid = f.parent.name.rsplit("-", 1)[-1]
        live = SESSIONS.get(sid)
        if live and live.status not in ("saved",):
            continue  # already resumed in this server
        plan = d["plan"]
        out.append({
            "id": sid, "title": plan["title"], "format": "ai" if plan.get("ai_assist") else plan["format"],
            "mode": "partner" if r.get("partner") else "solo", "saved_at": r.get("saved_at"),
            "elapsed": r.get("elapsed"), "duration": d["config"].get("duration"),
            "stage_idx": r.get("stage_idx", 0), "num_stages": len(plan["stages"]),
            "stage_title": plan["stages"][r.get("stage_idx", 0)]["title"],
            "library_id": d["config"].get("library_id"),
        })
    out.sort(key=lambda x: x.get("saved_at") or 0, reverse=True)
    return out


@app.post("/api/sessions/{sid}/resume")
async def resume_session(sid: str):
    live = SESSIONS.get(sid)
    if live and live.status == "live":
        return {"id": sid}
    d = _session_dir(sid)
    if not d or not (d / "session.json").exists():
        raise HTTPException(404, "saved practice not found")
    try:
        s = Session.load_saved(d)
    except (ValueError, KeyError, json.JSONDecodeError) as e:
        raise HTTPException(400, f"can't resume: {e}")
    await s.resume()
    SESSIONS[s.id] = s
    return {"id": s.id}


@app.delete("/api/saved/{sid}")
async def saved_discard(sid: str):
    """Drop a saved practice from the list. Its folder (transcript, code) stays in sessions/."""
    d = _session_dir(sid)
    if not d:
        raise HTTPException(404, "not found")
    f = d / "session.json"
    data = json.loads(f.read_text())
    if (data.get("resume") or {}).get("status") == "saved":
        data["resume"]["status"] = "discarded"
        f.write_text(json.dumps(data, indent=1, default=str))
    SESSIONS.pop(sid, None)
    return {"ok": True}


@app.websocket("/ws/{sid}")
async def ws_endpoint(ws: WebSocket, sid: str):
    await ws.accept()
    s = SESSIONS.get(sid)
    if not s:
        await ws.send_json({"type": "gone"})
        await ws.close()
        return
    s.sockets.add(ws)
    await ws.send_json(s.snapshot())
    try:
        while True:
            msg = await ws.receive_json()
            try:
                await s.handle(msg)
            except Exception:
                log.exception("handle failed for %s", msg.get("type"))
    except WebSocketDisconnect:
        pass
    finally:
        s.sockets.discard(ws)
