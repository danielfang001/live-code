"""Saved problems: library/<id>/plan.json + meta.json (title, settings, past attempts)."""

import json
import shutil
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "library"
ROOT.mkdir(exist_ok=True)


def _dir(pid: str) -> Path:
    if not pid.isalnum():
        raise ValueError("bad id")
    return ROOT / pid


def save(plan: dict, config: dict, data_from: Path | None = None) -> str:
    """data_from: the session's uploads folder. Datasets in it are kept so a replay has the same data."""
    from .workspace import copy_data

    pid = uuid.uuid4().hex[:10]
    d = _dir(pid)
    d.mkdir(parents=True)
    (d / "plan.json").write_text(json.dumps(plan))
    if data_from and data_from.exists():
        copy_data(data_from, d)  # lands in library/<id>/data/
        shutil.copytree(data_from, d / "inputs")  # everything attached, for new variants
    research = plan.get("research") or {}
    meta = {
        "id": pid,
        "title": plan["title"],
        "format": "ai" if plan.get("ai_assist") else plan["format"],
        "num_stages": len(plan["stages"]),
        "based_on": plan.get("based_on", ""),
        "company": config.get("company") or research.get("company", ""),
        "role": config.get("role") or research.get("role", ""),
        "prompt": config.get("prompt", ""),
        "duration": config.get("duration", 45),
        "attachments": config.get("attachments", []),
        # The original request, so "New variant" can ask for another problem from it.
        "request": {k: config.get(k) for k in ("prompt", "company", "role", "research", "format", "duration", "systems")},
        "systems": bool(plan.get("systems")),  # concurrency and systems topics
        "family": config.get("family") or pid,  # problems made from the same request share this
        "variant_of": config.get("variant_of"),
        "created_at": time.time(),
        "attempts": [],
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=1))
    return pid


def plan_path(pid: str) -> Path:
    return _dir(pid) / "plan.json"


def data_dir(pid: str) -> Path:
    return _dir(pid) / "data"


def inputs_dir(pid: str) -> Path:
    return _dir(pid) / "inputs"


def get_meta(pid: str) -> dict | None:
    f = _dir(pid) / "meta.json"
    return json.loads(f.read_text()) if f.exists() else None


def list_all() -> list[dict]:
    items = []
    for d in ROOT.iterdir():
        f = d / "meta.json"
        if f.exists():
            try:
                items.append(json.loads(f.read_text()))
            except json.JSONDecodeError:
                continue
    return sorted(items, key=lambda m: -max([m["created_at"]] + [a["at"] for a in m["attempts"]]))


def add_attempt(pid: str, attempt: dict):
    meta = get_meta(pid)
    if not meta:
        return
    meta["attempts"].append(attempt)
    (_dir(pid) / "meta.json").write_text(json.dumps(meta, indent=1))


def delete(pid: str) -> bool:
    d = _dir(pid)
    if not d.exists():
        return False
    shutil.rmtree(d)
    return True
