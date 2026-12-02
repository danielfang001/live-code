"""One interview session: state, event triggers, the interviewer loop, and the report."""

import asyncio
import difflib
import json
import logging
import re
import time
import traceback
import uuid
from pathlib import Path

from . import workspace, library, llm, planner, prompts, runner
from .notebook import Kernel, outputs_as_text

log = logging.getLogger("livecode.session")

# How eager the interviewer is. Multiplies every "wait this long before speaking up" threshold.
PROACTIVITY = {"low": 1.6, "normal": 1.0, "high": 0.65}
# Minimum seconds between the interviewer finishing a sentence and an unprompted remark.
COOLDOWN = {"low": 70, "normal": 40, "high": 25}

SPEECH_SETTLE = 2.2  # seconds of silence before a spoken chunk is handed to the interviewer
QUESTION_START = re.compile(
    r"^(can|could|should|shall|is|are|am|do|does|did|what|how|why|would|will|may|which|where|when|who)\b", re.I
)
QUESTION_PHRASES = (
    "can i", "should i", "is it ok", "is it okay", "is that ok", "is that okay", "do you", "do we", "are we",
    "does it", "hint", "clarify", "question", "can you", "could you", "would you", "am i", "is this right",
    "any input", "what do you think", "let me know", "makes sense?", "right?",
)

OPTIONAL = "optional"   # interviewer may speak; subject to cooldown and "don't interrupt" gating
PASSIVE = "passive"     # the candidate addressed the interviewer; always delivered
MANDATORY = "mandatory" # system needs a state change (time, stage solved); always delivered


def now() -> float:
    return time.time()


def looks_like_question(text: str) -> bool:
    t = text.strip().lower()
    return "?" in t or bool(QUESTION_START.match(t)) or any(p in t for p in QUESTION_PHRASES)


class Session:
    def __init__(self, root: Path, config: dict, existing: Path | None = None):
        self.id = existing.name.rsplit("-", 1)[-1] if existing else uuid.uuid4().hex[:10]
        self.dir = existing or root / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}"
        self.workdir = self.dir / "work"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.config = config
        self.p = PROACTIVITY.get(config.get("proactivity", "normal"), 1.0)
        self.cooldown = COOLDOWN.get(config.get("proactivity", "normal"), 40)

        self.status = "preparing"  # preparing | ready | live | ending | ended | error
        self.status_message = "Starting..."
        self.error = None
        self.plan: dict | None = None
        self.system_prompt = ""

        self.started_at: float | None = None
        self.ended_at: float | None = None
        self.stage_idx = 0
        self.phase = "working"  # working | followup
        self.stages: list[dict] = []
        self.transcript: list[dict] = []
        self.fired: set[str] = set()

        self.code = ""
        self.files: dict[str, str] = {}       # codebase format: path -> content
        self.base_files: dict[str, str] = {}
        self.active_file: str | None = None
        self.inputs_dir = self.dir / "inputs"  # files the user attached
        self.listing: list[dict] = []          # notebook format: every file in the folder
        self.cells: list[dict] = []
        self.kernel: Kernel | None = None
        self.last_test: dict | None = None

        self.mic_on = False
        self.solo = False  # practice mode: no interviewer, pausable clock
        self.partner = False  # practice mode with a helper who talks like the interviewer but is on your side
        self.paused_at: float | None = None  # real time the clock was paused
        self.paused_total = 0.0  # seconds spent paused so far
        self.selection = None  # what the candidate has highlighted: {target, start_line, end_line, text, at}
        self.last_edit_at = 0.0
        self.last_candidate_speech_at = 0.0  # final or interim speech
        self.last_candidate_msg_at = 0.0     # final speech or chat
        self.interviewer_done_at = 0.0       # estimated time TTS finished
        self.awaiting_reply = False

        self.speech_buffer: list[str] = []
        self.speech_task: asyncio.Task | None = None
        self.pending: list[dict] = []
        self.wake = asyncio.Event()
        self.thinking = False
        self.tasks: list[asyncio.Task] = []
        self.sockets: set = set()
        self.report: dict | None = None
        self.ai_chat: list[dict] = []  # AI-assisted rounds: the candidate's conversation with their AI assistant
        self.ai_busy = False
        self.last_ai_at = 0.0

    # ------------------------------------------------------------------ helpers

    @property
    def fmt(self) -> str:
        return self.plan["format"] if self.plan else "coding"

    @property
    def ai(self) -> bool:
        return bool(self.plan and self.plan.get("ai_assist"))

    @property
    def stage(self) -> dict:
        return self.plan["stages"][self.stage_idx]

    @property
    def rec(self) -> dict:
        return self.stages[self.stage_idx]

    @property
    def is_last_stage(self) -> bool:
        return self.stage_idx == len(self.plan["stages"]) - 1

    def clock(self) -> float:
        """Interview time: real time minus time spent paused (only solo practice can pause)."""
        t = self.paused_at if self.paused_at else now()
        return t - self.paused_total

    def elapsed(self) -> float:
        return (self.clock() - self.started_at) if self.started_at else 0.0

    def remaining(self) -> float:
        return self.config["duration"] * 60 - self.elapsed()

    def stage_elapsed(self) -> float:
        return self.clock() - self.rec["started_at"]

    def budget_s(self) -> float:
        return float(self.stage["time_budget_minutes"]) * 60

    def new_stage_record(self) -> dict:
        self.stage_start_files = dict(self.files)  # to check the candidate's own tests against the code before this stage
        return {
            "started_at": self.clock(), "ended_at": None, "passed_at": None, "status": "in_progress",
            "hints": 0, "test_runs": 0, "fail_streak": 0, "last_fail_sig": None,
            "followup_started": None, "assessment": None, "notes": [], "triggers": {},
            "last_review_at": now(), "reviewed_code": self.code, "best_pass": [0, 0],
            "checks_ok": None, "checks_hash": None, "checks_summary": "", "own_tests": None,
        }

    # ------------------------------------------------------------------ stages the interviewer judges

    @property
    def judged(self) -> bool:
        """The interviewer, not the tests, decides when this stage is done (its tests are only behavior checks)."""
        # Solo practice has no interviewer: those stages finish when their checks pass, like any other.
        return self.fmt != "notebook" and not self.solo and self.stage.get("completion") == "interviewer"

    def own_test_files(self) -> list[str]:
        """Test files the candidate wrote or changed."""
        if self.fmt != "codebase":
            return []
        return sorted(p for p, c in self.files.items() if runner.is_test_file(p) and c != self.base_files.get(p))

    async def check_own_tests(self) -> dict | None:
        """Runs the candidate's own tests on their code now, and on the code as it was when this stage started.
        A good test for a bug or feature passes now and fails on the old code."""
        paths = self.own_test_files()
        if not paths:
            self.rec["own_tests"] = None
            return None
        tests_now = {p: self.files[p] for p in paths}
        before_files = {p: c for p, c in self.stage_start_files.items() if not runner.is_test_file(p)} | {
            p: c for p, c in self.files.items() if runner.is_test_file(p)}
        now_res, before_res = await asyncio.gather(
            runner.run_pytest(self.workdir, self.files, paths, "own_now"),
            runner.run_pytest(self.workdir, before_files, paths, "own_before"),
        )
        total = now_res["passed"] + now_res["failed"] + now_res["errors"]
        catches = before_res["failed"] + before_res["errors"]
        text = (f"Candidate's own tests in {', '.join(paths)}: {total} test(s). On their current code: {now_res['summary']}. "
                f"On the code as it was when this stage started: {before_res['summary']}"
                + (f" ({catches} fail there, so those tests catch the change)" if catches else " (none fail there, so they don't catch the change yet)"))
        if now_res["failures"]:
            text += ". Failing now: " + "; ".join(now_res["failures"][:5])
        tests_hash = hash(tuple(sorted(tests_now.items())))
        self.rec["own_tests"] = {"text": text[:1200], "total": total, "pass_now": now_res["passed"], "catch": catches, "hash": tests_hash}
        return self.rec["own_tests"]

    def work_hash(self) -> int:
        return hash(self.code) if self.fmt == "coding" else hash(tuple(sorted(self.files.items())))

    async def refresh_checks(self):
        """Before the interviewer speaks on a judged stage: rerun the behavior checks and the candidate's own tests
        quietly if the code changed since the last run, so it knows whether the work is done."""
        if not self.judged or self.phase != "working" or self.status != "live":
            return
        h = self.work_hash()
        if self.rec["checks_hash"] == h:
            return
        tests = self.tests_in_scope()
        if tests:
            if self.fmt == "codebase":
                res = await runner.run_tests(self.workdir, None, tests, test_timeout=planner.test_timeout(self.plan), files=self.files)
            else:
                res = await runner.run_tests(self.workdir, self.code, tests)
            for r, t in zip(res["results"], tests):
                r["label"], r["stage"], r["hidden"] = t["label"], t["stage"], not t["visible"]
            self.note_checks(res)
        else:
            self.rec["checks_ok"], self.rec["checks_summary"] = True, "this stage has no automatic checks"
        if self.stage.get("candidate_writes_tests") or self.own_test_files():
            await self.check_own_tests()
        self.rec["checks_hash"] = h

    def note_checks(self, res: dict) -> bool:
        """Records a check run on a judged stage. Returns True when the checks just went from failing to passing."""
        ok = bool(not res["load_error"] and res["results"] and all(r["status"] == "passed" for r in res["results"]))
        was = self.rec["checks_ok"]
        self.rec["checks_ok"] = ok
        self.rec["checks_summary"] = self.test_summary(res, detail=True)
        return ok and not was

    def signal_rating(self, rec: dict | None = None, idx: int | None = None) -> str:
        rec = rec or self.rec
        idx = self.stage_idx if idx is None else idx
        if not rec["passed_at"]:
            return "below"
        budget = float(self.plan["stages"][idx]["time_budget_minutes"]) * 60
        used = (rec["passed_at"] - rec["started_at"]) / budget
        if used <= 0.75 and rec["hints"] == 0:
            return "exceeds"
        if used <= 1.25 and rec["hints"] <= 1:
            return "meets"
        return "below"

    # ------------------------------------------------------------------ messaging

    async def send(self, msg: dict):
        dead = []
        for ws in list(self.sockets):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)

    def public_stage(self, i: int) -> dict:
        s = self.plan["stages"][i]
        return {
            "title": s["title"],
            "prompt_markdown": s["prompt_markdown"],
            "visible_tests": [{"name": t["name"], "code": t["code"]} for t in s["tests"] if t["visible"]],
            "hidden_count": sum(1 for t in s["tests"] if not t["visible"]),
            "completion": "interviewer" if (self.fmt == "notebook" or s.get("completion") == "interviewer") else "tests",
            "status": self.stages[i]["status"] if i < len(self.stages) else "locked",
        }

    def snapshot(self) -> dict:
        snap = {
            "type": "state",
            "id": self.id,
            "status": self.status,
            "status_message": self.status_message,
            "error": self.error,
            "config": self.config,
            "server_now": now(),
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "elapsed": self.elapsed(),
            "paused": bool(self.paused_at),
            "solo": self.solo,
            "partner": self.partner,
            "transcript": self.transcript,
            "thinking": self.thinking,
            "report": self.report,
            "dir": str(self.dir),
        }
        if self.plan:
            unlocked = len(self.stages) if self.started_at else 0
            snap.update({
                "title": self.plan["title"],
                "format": self.fmt,
                "overview": self.plan["overview"],
                "interviewer_name": self.plan["interviewer_name"],
                "num_stages": len(self.plan["stages"]),
                "stage_idx": self.stage_idx,
                "phase": self.phase,
                "stages": [self.public_stage(i) for i in range(unlocked)],
                "code": self.code,
                "cells": self.cells,
                "files": self.files,
                "base_files": self.base_files,
                "listing": self.listing,
                "active_file": self.active_file,
                "based_on": self.plan.get("based_on", ""),
                "library_id": self.config.get("library_id"),
                "variant": self.public_variant(),
                "research": self.public_research(),
                "last_test": self.last_test,
                "ai": self.ai,
                "systems": bool(self.plan and self.plan.get("systems")),
                "ai_chat": self.ai_chat,
                "ai_busy": self.ai_busy,
            })
        return snap

    async def send_state(self):
        await self.send(self.snapshot())

    async def add_transcript(self, role: str, text: str, kind: str = "speech", **extra) -> dict:
        entry = {"t": self.elapsed(), "role": role, "kind": kind, "text": text, **extra}
        self.transcript.append(entry)
        await self.send({"type": "transcript", "entry": entry})
        return entry

    async def set_status(self, message: str):
        self.status_message = message
        await self.send({"type": "status", "status": self.status, "message": message})

    def public_variant(self) -> dict | None:
        """Why this "Generate similar" problem: the pitch and the weak spots only, nothing that gives away the bugs."""
        v = (self.plan or {}).get("variant")
        if not v:
            return None
        b = v.get("brief") or {}
        opts = v.get("options") or {}
        return {
            "similarity": opts.get("similarity", "balanced"), "notes": opts.get("notes", ""),
            "of": v.get("of", []), "pitch": (v.get("check") or {}).get("pitch") or b.get("pitch", ""),
            "weak_spots": b.get("weak_spots", []) if opts.get("weak_spots", True) else [],
            "rewritten": bool((v.get("check") or {}).get("rewritten")),
        }

    def public_research(self) -> dict | None:
        r = (self.plan or {}).get("research")
        if not r:
            return None
        return {
            "company": r["company"], "role": r["role"], "round": r["round"],
            "interview_process": r["interview_process"], "confidence": r["confidence"],
            "sources": r.get("sources") or [{"title": q["source_url"], "url": q["source_url"]} for q in r["reported_questions"]],
        }

    def materials_text(self) -> str:
        """Describes the attached files for claude -p: small text files inline, the rest by path."""
        if not self.inputs_dir.exists():
            return ""
        parts = []
        for f in sorted(self.inputs_dir.iterdir()):
            if not f.is_file():
                continue
            rel = f"inputs/{f.name}"
            text = None
            if f.stat().st_size <= 40_000 and f.suffix.lower() not in (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".docx", ".zip"):
                try:
                    text = f.read_text()
                except UnicodeDecodeError:
                    text = None
            note = ""
            if f.suffix.lower() in workspace.DATA_EXT:
                note = (f"\n(Data file. It is already copied into the notebook folder as data/{f.name}: "
                        f"{workspace.describe_table(f)})")
                if f.stat().st_size > 8_000:
                    text = None
            elif f.suffix.lower() in workspace.RAW_EXT:
                note = f"\n(Raw data file. It is already copied into the notebook folder as data/{f.name}; the candidate parses it.)"
                if f.stat().st_size > 8_000:
                    text = text[:3000] + "\n... (first 3000 characters)" if text else None
            if text is not None:
                parts.append(f"=== {rel} ==={note}\n{text}")
            else:
                parts.append(f"=== {rel} ({f.stat().st_size // 1024} KB): open it with the Read tool ==={note}")
        if not parts:
            return ""
        return "MATERIALS THE CANDIDATE ATTACHED (paths are relative to your working directory):\n" + "\n\n".join(parts)

    def save(self):
        try:
            data = {
                "config": self.config, "plan": self.plan, "stages": self.stages, "transcript": self.transcript,
                "code": self.code, "files": self.files, "cells": [{"source": c["source"], "outputs_text": outputs_as_text(c.get("outputs", []))} for c in self.cells],
                "report": self.report, "started_at": self.started_at, "ended_at": self.ended_at,
                "ai_chat": self.ai_chat,
            }
            if self.status == "saved":
                # Everything needed to pick this practice up again later, even after a server restart.
                data["resume"] = {
                    "status": "saved", "saved_at": now(), "stage_idx": self.stage_idx, "phase": self.phase,
                    "solo": self.solo, "partner": self.partner, "paused_total": self.paused_total, "paused_at": self.paused_at,
                    "base_files": self.base_files, "active_file": self.active_file, "listing": self.listing,
                    "cells": self.cells, "fired": sorted(self.fired), "stage_start_files": getattr(self, "stage_start_files", {}),
                    "elapsed": self.elapsed(),
                }
            (self.dir / "session.json").write_text(json.dumps(data, indent=1, default=str))
        except Exception:
            log.exception("save failed")

    # ------------------------------------------------------------------ preparation

    def fit_budgets(self):
        """A saved problem started with a different length: stretch or shrink each stage's time to match,
        so a 60-minute problem started at 75 minutes gives every stage proportionally more time."""
        stages = self.plan.get("stages") or []
        total = sum(float(st.get("time_budget_minutes") or 0) for st in stages)
        want = 0.85 * float(self.config.get("duration") or 0)
        if total <= 0 or want <= 0 or abs(total - want) < 1:
            return
        for st in stages:
            st["time_budget_minutes"] = round(float(st["time_budget_minutes"]) * want / total)

    async def prepare(self):
        try:
            reuse = self.config.get("plan_file")
            # Uploaded datasets go straight into the notebook folder as data/<name>.
            workspace.copy_data(self.inputs_dir, self.workdir)
            if reuse and self.config.get("library_id"):
                workspace.copy_data(library.data_dir(self.config["library_id"]), self.workdir)
            if reuse:
                # Replays a saved plan (used for testing and "same problem again").
                self.plan = json.loads(Path(reuse).read_text())
                self.fit_budgets()
                await planner.verify(self.plan, self.workdir)
            else:
                self.plan = await planner.make_plan(self.config, self.workdir, str(self.dir), self.set_status, self.materials_text())
                self.config["library_id"] = library.save(self.plan, self.config, data_from=self.inputs_dir)
            self.system_prompt = prompts.system_prompt(self.plan, self.config)
            if self.fmt == "notebook":
                await self.set_status("Starting the Python kernel...")
                self.kernel = Kernel(self.workdir)
                await self.kernel.start()
                self.files = workspace.text_files(self.workdir)
                self.base_files = dict(self.files)
                self.listing = workspace.scan(self.workdir)
                self.active_file = None  # None = the notebook tab
                self.cells = [
                    {"id": uuid.uuid4().hex[:8], "source": "import pandas as pd\nimport numpy as np\nimport matplotlib.pyplot as plt\n", "outputs": [], "count": None},
                    {"id": uuid.uuid4().hex[:8], "source": "", "outputs": [], "count": None},
                ]
            elif self.fmt == "codebase":
                self.base_files = planner.files_dict(self.plan["files"])
                self.files = dict(self.base_files)
                readme = next((p for p in self.files if p.lower() == "readme.md"), None)
                self.active_file = readme or next(iter(self.files), None)
            else:
                self.code = self.plan["stages"][0]["starter_code"] or ""
            self.status = "ready"
            self.status_message = "Ready"
            self.save()
            await self.send_state()
        except Exception as e:
            log.exception("prepare failed")
            self.status = "error"
            self.error = f"Couldn't prepare the interview: {e}"
            await self.send_state()

    # ------------------------------------------------------------------ lifecycle

    @property
    def practice(self) -> bool:
        """Practice modes: the clock can pause and the candidate moves between stages themselves."""
        return self.solo or self.partner

    async def start(self, solo: bool = False, partner: bool = False):
        if self.status != "ready":
            return
        self.solo = solo
        self.partner = partner and not solo
        self.config["solo"] = solo
        self.config["partner"] = self.partner
        if self.partner:
            self.system_prompt = prompts.system_prompt(self.plan, self.config)  # the partner's version
        self.status = "live"
        self.started_at = now()
        self.stages = [self.new_stage_record()]
        self.last_edit_at = now()
        what = "Solo practice" if solo else ("Practice with a partner" if self.partner else "Interview")
        await self.add_transcript("system", f"{what} started. Stage 1: {self.stage['title']}", kind="event")
        await self.send_state()
        if solo:
            # No interviewer: only the clock runs (to end at time's up).
            self.tasks = [asyncio.create_task(self.ticker())]
            return
        self.tasks = [asyncio.create_task(self.worker()), asyncio.create_task(self.ticker())]
        self.push("session_start", MANDATORY)

    async def set_paused(self, paused: bool):
        if not self.practice or self.status != "live":
            return
        if paused and not self.paused_at:
            self.paused_at = now()
            await self.add_transcript("system", "Timer paused", kind="event")
        elif not paused and self.paused_at:
            self.paused_total += now() - self.paused_at
            self.paused_at = None
            await self.add_transcript("system", "Timer resumed", kind="event")
        await self.send_state()

    async def solo_next(self):
        """Practice: the candidate moves on themselves (after passing, or to skip)."""
        if not self.practice or self.status != "live":
            return
        if self.phase == "working" and self.stage.get("spec_level") == "open" and not self.stage["tests"]:
            await self.mark_passed()  # a discussion question: nothing to check, moving on means answered
        last = self.is_last_stage
        await self.advance({"rating": self.signal_rating(), "evidence": "(practice: rated from tests and time)"}, forced=False)
        if self.partner and not last and self.status == "live":
            self.push("partner_next", MANDATORY)

    async def finish(self, reason: str, feedback: bool = True):
        if self.status not in ("live",):
            return
        self.status = "ending"
        if self.paused_at:
            self.paused_total += now() - self.paused_at
            self.paused_at = None
        self.ended_at = self.clock()
        rec = self.rec
        if rec["status"] == "in_progress":
            rec["status"] = "passed" if rec["passed_at"] else "incomplete"
            rec["ended_at"] = self.clock()
        if not rec["assessment"]:
            rec["assessment"] = {"rating": self.signal_rating(), "evidence": "(auto) interview ended during this stage"}
        await self.add_transcript("system", f"Interview ended ({reason}).", kind="event")
        if feedback:
            await self.set_status("Writing your feedback report...")
        await self.send_state()
        for t in self.tasks:
            if t is not asyncio.current_task():
                t.cancel()
        self.save()
        if not feedback:
            self.report = {"error": "You ended this practice without feedback.", "no_feedback": True}
        else:
            try:
                self.report = await self.make_report()
            except Exception as e:
                log.exception("report failed")
                self.report = {"error": f"Couldn't write the report: {e}"}
        self.status = "ended"
        self.save()
        if self.config.get("library_id"):
            try:
                library.add_attempt(self.config["library_id"], {
                    "at": self.started_at or now(),
                    "minutes": round((self.ended_at - self.started_at) / 60) if self.started_at else 0,
                    "recommendation": (self.report or {}).get("recommendation"),
                    "stages_passed": sum(1 for r in self.stages if r["passed_at"]),
                    "num_stages": len(self.plan["stages"]),
                    "session_dir": str(self.dir),
                    "solo": self.solo,
                    "partner": self.partner,
                })
            except Exception:
                log.exception("couldn't record attempt")
        if self.kernel:
            await self.kernel.shutdown()
        await self.send_state()

    async def save_and_exit(self, reason: str = "Saved and exited"):
        """Practice only: stop the clock, write everything to disk and close. Resume picks it up from there."""
        if not self.practice or self.status != "live":
            return
        if not self.paused_at:
            self.paused_at = now()
        await self.add_transcript("system", reason, kind="event")
        self.status = "saved"
        for t in self.tasks + ([self.speech_task] if self.speech_task else []):
            if t is not asyncio.current_task():
                t.cancel()
        self.tasks = []
        self.save()
        await self.send_state()
        if self.kernel:
            await self.kernel.shutdown()
            self.kernel = None

    @classmethod
    def load_saved(cls, session_dir: Path) -> "Session":
        """A practice session saved with save_and_exit, rebuilt from its folder."""
        d = json.loads((session_dir / "session.json").read_text())
        r = d.get("resume") or {}
        if r.get("status") != "saved":
            raise ValueError("this session wasn't saved for later")
        s = cls(session_dir.parent, d["config"], existing=session_dir)
        s.plan, s.stages, s.transcript = d["plan"], d["stages"], d["transcript"]
        s.code, s.files, s.ai_chat = d.get("code") or "", d.get("files") or {}, d.get("ai_chat") or []
        s.started_at = d["started_at"]
        s.stage_idx, s.phase = r["stage_idx"], r["phase"]
        s.solo, s.partner = r["solo"], r["partner"]
        s.paused_total, s.paused_at = r["paused_total"], r["paused_at"] or r["saved_at"]
        s.base_files, s.active_file, s.listing = r.get("base_files") or {}, r.get("active_file"), r.get("listing") or []
        s.cells = r.get("cells") or []
        s.fired = set(r.get("fired") or [])
        s.stage_start_files = r.get("stage_start_files") or dict(s.files)
        s.status = "saved"
        return s

    async def resume(self):
        """Start a loaded saved session again: clock running, interviewer or partner back, fresh notebook kernel."""
        if self.status != "saved":
            return
        self.system_prompt = prompts.system_prompt(self.plan, self.config)
        if self.fmt == "notebook":
            self.kernel = Kernel(self.workdir)
            await self.kernel.start()
            self.listing = workspace.scan(self.workdir)
            for c in self.cells:
                c["count"], c["running"] = None, False  # outputs stay for reading, but the variables are gone
        for r in self.stages:
            r["last_review_at"] = now()
        if self.paused_at:
            self.paused_total += now() - self.paused_at
            self.paused_at = None
        self.status = "live"
        self.last_edit_at = now()
        what = "Resumed. The notebook's kernel is new, so run your cells again (⤒▶ runs from the top)." if self.fmt == "notebook" else "Resumed"
        await self.add_transcript("system", what, kind="event")
        self.save()
        self.tasks = [asyncio.create_task(self.ticker())]
        if not self.solo:
            self.tasks.append(asyncio.create_task(self.worker()))

    async def abandon(self):
        """Closed tab for 15+ minutes: stop without a report (saves model calls). Practice is saved instead."""
        if self.status != "live":
            return
        if self.practice:
            await self.save_and_exit("Saved automatically (the tab was closed for 15 minutes)")
            return
        self.status = "ended"
        self.ended_at = now()
        self.report = {"error": "This session was closed without finishing, so there's no report."}
        for t in self.tasks:
            if t is not asyncio.current_task():
                t.cancel()
        self.save()
        if self.kernel:
            await self.kernel.shutdown()

    # ------------------------------------------------------------------ events

    def push(self, kind: str, level: str, **data):
        if self.solo:
            return  # nobody to call
        self.pending.append({"type": kind, "level": level, "stage": self.stage_idx, "at": now(), **data})
        self.wake.set()

    def can_interrupt(self) -> bool:
        t = now()
        if t - self.last_candidate_speech_at < 4:
            return False  # they're mid-sentence
        if t < self.interviewer_done_at + self.cooldown:
            return False
        return True

    def trig_count(self, kind: str) -> int:
        return self.rec["triggers"].get(kind, 0)

    def pending_has(self, kind: str) -> bool:
        return any(e["type"] == kind for e in self.pending)

    async def ticker(self):
        try:
            while self.status == "live":
                await asyncio.sleep(2)
                try:
                    self.check_triggers()
                except Exception:
                    log.exception("trigger check failed")
        except asyncio.CancelledError:
            pass

    def check_triggers(self):
        t = now()
        # Nobody connected (tab closed): don't interview an empty room.
        if not self.sockets:
            self.last_seen = getattr(self, "last_seen", t)
            if t - self.last_seen > 15 * 60:
                asyncio.create_task(self.abandon())
            return
        self.last_seen = t
        rem = self.remaining()
        dur = self.config["duration"]
        if self.solo:
            if not self.paused_at and rem <= 0:
                asyncio.create_task(self.finish("time's up"))
            return
        if self.partner and self.paused_at:
            return  # paused: the partner still answers when spoken to, but nothing is timed

        # Session-wide time triggers.
        if rem <= -45:
            # The time_up turn failed or hung; end without it.
            asyncio.create_task(self.finish("time's up"))
            return
        if rem <= 0 and "time_up" not in self.fired:
            self.fired.add("time_up")
            self.push("time_up", MANDATORY)
            return
        for mins in (10, 5):
            key = f"warn_{mins}"
            if rem <= mins * 60 and key not in self.fired and dur >= mins * 3:
                self.fired.add(key)
                self.push("time_warning", MANDATORY, minutes=mins)

        if self.thinking or self.pending:
            return
        rec = self.rec
        stage_el = self.stage_elapsed()
        budget = self.budget_s()

        if self.phase == "followup":
            if not self.partner and rec["followup_started"] and t - rec["followup_started"] > 300 * max(self.p, 0.8) and not self.trig_count("followup_timeout"):
                self.push("followup_timeout", MANDATORY)
            return

        # Over budget. (A practice partner never forces you on; you move on yourself.)
        if not self.partner and not self.is_last_stage and stage_el > budget * 1.6 and not self.trig_count("time_hard"):
            self.push("time_hard", MANDATORY, budget=self.stage["time_budget_minutes"])
            return
        if stage_el > budget and not self.trig_count("time_soft"):
            self.push("time_soft", OPTIONAL, budget=self.stage["time_budget_minutes"])
            return

        last_activity = max(self.last_edit_at, self.last_ai_at, self.last_candidate_speech_at, self.last_candidate_msg_at, self.interviewer_done_at, rec["started_at"])
        # Nothing happening.
        idle_for = t - last_activity
        if idle_for > 110 * self.p and self.trig_count("idle") < 4 and t - self.kernel_busy_since() > 30:
            self.push("idle", OPTIONAL, seconds=int(idle_for))
            return

        # Coding without explaining.
        quiet_for = t - max(self.last_candidate_msg_at, rec["started_at"], self.interviewer_done_at)
        limit = 240 * self.p
        cap = 2 if self.mic_on else 1
        if quiet_for > limit and t - self.last_edit_at < 60 and self.trig_count("silent_coder") < cap:
            self.push("silent_coder", OPTIONAL, minutes=round(quiet_for / 60, 1))
            return

        # Periodic look at the work.
        current = self.work_text()
        if (
            t - rec["last_review_at"] > 150 * self.p
            and t - self.last_edit_at < 90
            and abs(len(current) - len(rec["reviewed_code"])) + self._diff_size(rec["reviewed_code"], current) > 150
            and self.trig_count("code_review") < 3
        ):
            self.push("code_review", OPTIONAL)

    def kernel_busy_since(self) -> float:
        return now() if (self.kernel and self.kernel.busy) else 0.0

    @staticmethod
    def _diff_size(a: str, b: str) -> int:
        la, lb = set(a.splitlines()), set(b.splitlines())
        return sum(len(l) for l in la ^ lb)

    def work_text(self) -> str:
        if self.fmt == "codebase":
            return "\n".join(f"## {p}\n{c}" for p, c in self.files.items())
        if self.fmt == "notebook":
            return "\n".join(c["source"] for c in self.cells)
        return self.code

    # ------------------------------------------------------------------ the interviewer loop

    async def worker(self):
        try:
            while self.status == "live":
                await self.wake.wait()
                self.wake.clear()
                if not self.pending:
                    continue
                events, self.pending = self.pending, []
                # Drop stage-specific events that went stale because the stage changed.
                events = [e for e in events if e["stage"] == self.stage_idx or e["type"] in ("chat", "speech", "time_up", "time_warning")]
                if not events:
                    continue
                important = [e for e in events if e["level"] != OPTIONAL]
                if not important and not self.can_interrupt():
                    continue
                # Keep at most one optional event of each type.
                seen, deduped = set(), []
                for e in events:
                    if e["level"] == OPTIONAL and e["type"] in seen:
                        continue
                    seen.add(e["type"])
                    deduped.append(e)
                await self.run_turn(deduped)
                if self.pending:
                    self.wake.set()
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("worker crashed")

    def allowed_actions(self, events: list[dict]) -> list[str]:
        types = {e["type"] for e in events}
        if "time_up" in types:
            return ["end_interview"]
        if types & {"time_hard", "followup_timeout"}:
            return ["end_interview"] if self.is_last_stage else ["advance_stage"]
        acts = ["none"]
        if self.phase == "working":
            if self.rec["hints"] < len(self.stage["hints"]):
                acts.append("give_hint")
            if self.fmt == "notebook" or (self.judged and self.rec["checks_ok"]):
                acts.append("accept_answer")
            if not self.is_last_stage:
                acts.append("advance_stage")
        elif not self.is_last_stage:
            acts.append("advance_stage")
        acts.append("end_interview")
        return acts

    async def run_turn(self, events: list[dict]):
        try:
            await self.refresh_checks()
        except Exception:
            log.exception("check refresh failed")
        allowed = self.allowed_actions(events)
        prompt = self.turn_prompt(events, allowed)
        self.thinking = True
        await self.send({"type": "thinking", "on": True})
        stage_at_start = self.stage_idx
        try:
            result = await llm.ask_json(
                self.system_prompt, prompt, prompts.turn_schema(allowed),
                model=llm.TURN_MODEL, timeout=90, cwd=str(self.dir), effort=llm.TURN_EFFORT,
            )
        except Exception as e:
            log.error("turn failed: %s", e)
            await self.add_transcript("system", f"Interviewer error: {e}", kind="event")
            if any(e2["type"] == "chat" for e2 in events) or any(e2["level"] == MANDATORY for e2 in events):
                # Try once more later.
                for ev in events:
                    if ev["level"] != OPTIONAL and not ev.get("retried"):
                        ev["retried"] = True
                        self.pending.append(ev)
            return
        finally:
            self.thinking = False
            await self.send({"type": "thinking", "on": False})

        log.info("turn %s -> action=%s say=%r", [e["type"] for e in events], result.get("action"), (result.get("say") or "")[:80])
        if self.status != "live" or self.stage_idx != stage_at_start:
            return

        # Count delivered triggers.
        for e in events:
            if e["stage"] == self.stage_idx:
                self.rec["triggers"][e["type"]] = self.rec["triggers"].get(e["type"], 0) + 1
            if e["type"] == "code_review":
                self.rec["last_review_at"] = now()
                self.rec["reviewed_code"] = self.work_text()
        if any(e["type"] in ("chat", "speech", "submit") for e in events):
            self.awaiting_reply = False

        await self.apply(result, events, allowed)

    async def apply(self, result: dict, events: list[dict], allowed: list[str]):
        say = (result.get("say") or "").strip()
        action = result.get("action", "none")
        if action not in allowed:
            action = "none"
        note = (result.get("private_note") or "").strip()
        if note:
            self.rec["notes"].append(f"[{prompts.fmt_clock(self.elapsed())}] {note}")
        assessment = result.get("stage_assessment")
        types = {e["type"] for e in events}

        # Guard: don't let the model skip a stage early unless the candidate asked or time forced it.
        if action == "advance_stage" and self.phase == "working":
            asked = types & {"chat", "speech"}
            if not asked and not (types & {"time_hard", "followup_timeout"}) and self.stage_elapsed() < self.budget_s():
                action = "none"

        hl = self.resolve_highlight(result.get("highlight")) if say else None
        if hl:
            await self.send({"type": "highlight", "highlight": hl})
        ed = self.resolve_edit(result.get("edit")) if say else None
        if ed:
            await self.send({"type": "interviewer_edit", "edit": ed})
        if say:
            await self.interviewer_says(say, action, hl, ed)

        if action == "give_hint":
            self.rec["hints"] += 1
            await self.add_transcript("system", f"Hint {self.rec['hints']} given", kind="event")
        elif action == "accept_answer" and self.phase == "working":
            await self.mark_passed()
        elif action == "advance_stage":
            await self.advance(assessment, forced=bool(types & {"time_hard"}))
        elif action == "end_interview":
            if assessment and not self.rec["assessment"]:
                self.rec["assessment"] = assessment
            reason = "time's up" if "time_up" in types else "interviewer ended it"
            asyncio.create_task(self.finish(reason))
        self.save()

    async def interviewer_says(self, text: str, action: str = "none", hl: dict | None = None, ed: dict | None = None):
        words = len(text.split())
        self.interviewer_done_at = now() + words / 2.6 + 1
        self.awaiting_reply = text.rstrip().endswith("?")
        extra = {"highlight": self.hl_label(hl), "highlight_ref": hl} if hl else {}
        if ed:
            extra["edit"] = self.edit_label(ed)
            extra["edit_text"] = ed["new_text"][:400]
            extra["proposal"] = ed
        await self.add_transcript("interviewer", text, kind="speech", action=action, live=True, **extra)

    async def mark_passed(self):
        rec = self.rec
        if rec["passed_at"]:
            return
        rec["passed_at"] = self.clock()
        rec["status"] = "passed"
        rec["followup_started"] = now()
        self.phase = "followup"
        await self.add_transcript("system", f"Stage {self.stage_idx + 1} solved in {prompts.fmt_clock(rec['passed_at'] - rec['started_at'])}", kind="event")
        await self.send_state()

    async def advance(self, assessment: dict | None, forced: bool):
        rec = self.rec
        rec["ended_at"] = self.clock()
        if rec["status"] == "in_progress":
            rec["status"] = "passed" if rec["passed_at"] else ("timed_out" if forced else "skipped")
        rec["assessment"] = assessment or {"rating": self.signal_rating(), "evidence": "(auto)"}
        if self.is_last_stage:
            asyncio.create_task(self.finish("all stages done"))
            return
        self.stage_idx += 1
        self.phase = "working"
        self.stages.append(self.new_stage_record())
        starter = self.stage.get("starter_code") or ""
        if self.fmt == "coding" and starter.strip():
            self.code = self.code.rstrip() + "\n\n\n# ---- Level " + str(self.stage_idx + 1) + " ----\n" + starter
            self.stages[-1]["reviewed_code"] = self.code
            await self.send({"type": "code_replace", "code": self.code})
        await self.add_transcript("system", f"Stage {self.stage_idx + 1} unlocked: {self.stage['title']}", kind="event")
        await self.send_state()

    # ------------------------------------------------------------------ prompt for one turn

    def turn_prompt(self, events: list[dict], allowed: list[str]) -> str:
        rec = self.rec
        stage = self.stage
        n = len(self.plan["stages"])
        L = []
        L.append(f"TIME: {prompts.fmt_clock(self.elapsed())} elapsed of {self.config['duration']}:00 ({prompts.fmt_clock(self.remaining())} left).")
        L.append(
            f"CURRENT STAGE: {self.stage_idx + 1} of {n}, \"{stage['title']}\". Phase: {self.phase}. "
            f"Stage time: {prompts.fmt_clock(self.stage_elapsed())} of {stage['time_budget_minutes']} min budget."
        )
        level = stage.get("spec_level", "exact")
        L.append(f"WHAT THIS STAGE TESTS: {', '.join(stage.get('evaluates') or []) or '-'}. Ticket detail: {level}.")
        if level in ("product", "symptom"):
            L.append("This ticket is deliberately vague. The edge-case rules are only in your clarifications: answer when asked, don't volunteer them. "
                     "In private_note, record whether they asked about the important ones or assumed. If a hidden check fails because of a rule "
                     "they never asked about, nudge them to ask (\"anything you'd want to confirm about ties?\") rather than stating the rule.")
        elif level == "open":
            L.append("This is a discussion stage: no code is needed unless they want to sketch. Probe their reasoning; one or two follow-ups at most.")
        if self.judged:
            L.append(f"HOW THIS STAGE ENDS: you decide. Done when: {stage.get('done_when') or 'the work meets the rubric'}. "
                     "When it is done, use accept_answer and ask your first follow-up in the same reply. "
                     "accept_answer is only offered once the automatic checks pass.")
            L.append("AUTOMATIC CHECKS (run quietly on their current code): "
                     + ("not run yet" if rec["checks_ok"] is None else ("all pass. " if rec["checks_ok"] else "not passing. ") + rec["checks_summary"]))
            if stage.get("candidate_writes_tests"):
                own = rec.get("own_tests")
                L.append("THEIR OWN TESTS: " + (own["text"] if own else "they haven't written or changed any test file yet."))
            elif rec.get("own_tests"):
                L.append("THEIR OWN TESTS (not required this stage): " + rec["own_tests"]["text"])
        L.append(f"Hints given this stage: {rec['hints']} of {len(stage['hints'])}.")
        if rec["hints"] < len(stage["hints"]):
            L.append(f"NEXT HINT (only if you choose give_hint): {stage['hints'][rec['hints']]}")
        if self.phase == "followup":
            L.append(f"Stage solved after {prompts.fmt_clock(rec['passed_at'] - rec['started_at'])}. Follow-up questions to ask: {json.dumps(stage['follow_up_questions'])}. Check the conversation for which you already asked.")
        L.append(f"SIGNAL RATING for this stage so far (from tests/time/hints): {self.signal_rating()}" + ("" if rec["passed_at"] else " (not solved yet)"))
        if not self.is_last_stage:
            nxt = self.plan["stages"][self.stage_idx + 1]
            L.append(f"NEXT STAGE (introduce it if you advance): \"{nxt['title']}\": {nxt['prompt_markdown'][:600]}")
        L.append(f"Candidate mic: {'on' if self.mic_on else 'off (they can only type)'}.")
        if rec["notes"]:
            L.append("YOUR NOTES THIS STAGE: " + " | ".join(rec["notes"][-8:]))
        L.append("")

        if self.fmt == "codebase":
            L.append("PROJECT FILES: " + ", ".join(sorted(self.files)))
            L.append(f"Candidate currently has open: {self.active_file}")
            diff = prompts.repo_diff(self.base_files, self.files)
            L.append("CANDIDATE'S CHANGES vs the original project (unified diff):")
            L.append(diff if diff.strip() else "(no changes yet)")
            if self.active_file in self.files:
                L.append(f"OPEN FILE {self.active_file} (live):")
                L.append(prompts.number_lines(self.files[self.active_file])[:12000])
            if self.last_test:
                L.append("")
                L.append("LAST TEST RUN: " + self.test_summary(self.last_test, detail=True))
        elif self.fmt == "coding":
            L.append("CANDIDATE'S CODE (live):")
            L.append(prompts.number_lines(self.code))
            if self.last_test:
                L.append("")
                L.append("LAST TEST RUN: " + self.test_summary(self.last_test, detail=True))
        else:
            L.append("FILES IN THE NOTEBOOK FOLDER: " + ", ".join(
                f"{f['path']} ({f['size'] // 1024 or 1} KB)" for f in self.listing))
            diff = prompts.repo_diff(self.base_files, self.files)
            if diff.strip():
                L.append("CANDIDATE'S CHANGES TO FILES (unified diff):")
                L.append(diff[:8000])
            if self.active_file:
                L.append(f"Candidate is looking at the file {self.active_file} instead of the notebook.")
            L.append("")
            L.append("CANDIDATE'S NOTEBOOK (live):")
            for i, c in enumerate(self.cells):
                L.append(f"--- cell {i + 1} [{c.get('count') or ' '}] ---")
                L.append(prompts.number_lines(c["source"]))
                out = outputs_as_text(c.get("outputs", []), 1200)
                if out:
                    L.append(f"  >> output:\n{out}")
        L.append("")

        if self.ai:
            L.append(self.ai_log(limit=14, clip=700))
            L.append("")

        if self.selection:
            sel = self.selection
            L.append(f"CANDIDATE IS HIGHLIGHTING (selected on their screen right now, {int(now() - sel['at'])}s ago): {self.hl_label(sel)}")
            L.append(sel["text"][:1500])
            L.append("If they say \"this\", \"here\" or \"this line\", they most likely mean the highlighted code.")
            L.append("")

        L.append("RECENT CONVERSATION (oldest first):")
        for e in self.transcript[-45:]:
            who = {"interviewer": "You", "candidate": "Candidate", "system": "(event)"}[e["role"]]
            how = " (typed)" if e["kind"] == "chat" else ""
            tag = ""
            if e.get("highlight"):
                tag = f" [you highlighted {e['highlight']}]" if e["role"] == "interviewer" else f" [while highlighting {e['highlight']}: {e.get('highlight_text', '')[:150]!r}]"
            if e.get("edit"):
                st = (e.get("proposal") or {}).get("status", "proposed")
                st = {"proposed": "they haven't applied it yet", "applied": "they applied it", "rejected": "they rejected it"}.get(st, st)
                tag += f" [you {e['edit']}: {e.get('edit_text', '')[:150]!r}; {st}]"
            L.append(f"[{prompts.fmt_clock(e['t'])}] {who}{how}{tag}: {e['text']}")
        L.append("")

        L.append("WHY YOU'RE BEING CALLED NOW:")
        for e in events:
            L.append("- " + self.trigger_text(e))
        L.append("")
        L.append("ALLOWED ACTIONS: " + "; ".join(f"{a} = {prompts.ACTION_HELP[a]}" for a in allowed))
        L.append('Reply with JSON: say ("" to stay silent), action, private_note, stage_assessment when advancing or ending, highlight only when you point at specific code, and edit only for a small fix in their code (see TYPING IN THEIR CODE).')
        return "\n".join(L)

    def trigger_text(self, e: dict) -> str:
        k = e["type"]
        if k == "partner_next":
            return (f"The candidate moved on to stage {self.stage_idx + 1} themselves. In one short sentence, say what this part is about and that they can "
                    "ask you anything. Don't read the prompt aloud.")
        if k == "session_start" and self.partner:
            return ("Practice is starting. Say hi as their practice partner in one sentence (use your name), say they can ask you anything, "
                    "pause whenever they want, and move on with the Next button when they're ready. Then say in one sentence what stage 1 is about. Under 60 words.")
        if k == "session_start":
            return (
                "The interview is starting. Greet the candidate by introducing yourself in one sentence. In one sentence say how "
                "this works: think out loud, ask clarifying questions anytime, "
                + ("run the tests whenever you like." if self.fmt in ("coding", "codebase") else "use the notebook however you like, and hit Submit or tell me when you have an answer.")
                + (" Also say they can use the AI assistant on the right however they normally would, and you'd like them to talk you through what they ask it and what they keep." if self.ai else "")
                + " Then introduce stage 1 in one or two sentences (the full text is on their screen) and invite questions. Under 70 words total."
            )
        if k == "chat":
            return f'The candidate typed to you: "{e["text"]}". Reply to it (you must say something).'
        if k == "speech":
            text = e["text"]
            if e.get("reply"):
                return f'The candidate said (speech-to-text): "{text}". This is likely their answer to your last question. Respond to it: acknowledge briefly, probe once if it\'s vague or wrong, or move on as the phase requires.'
            if e.get("question"):
                return f'The candidate said (speech-to-text): "{text}". This may be a question to you. If it is, answer it. If they are only thinking out loud to themselves, stay silent.'
            return (
                f'The candidate is thinking out loud (speech-to-text): "{text}". Usually stay silent. Speak only if they address you, '
                "or they just laid out an approach and paused (then a brief okay, or one question about a real flaw), "
                "or they state something clearly wrong that will waste a lot of their time."
            )
        if k == "stage_passed":
            return (
                f"All tests for stage {self.stage_idx + 1} now pass, including hidden ones. Acknowledge it in a few words (no gushing), "
                "then ask your first follow-up question. Don't advance yet."
            )
        if k == "checks_passed":
            return (
                f"The automatic checks for stage {self.stage_idx + 1} now pass. You decide whether the stage is done (see HOW THIS STAGE ENDS). "
                "If everything in done_when is met, use accept_answer, acknowledge briefly and ask your first follow-up. "
                "If something is missing (for example their own tests, or a question you wanted them to settle), say what's left in one sentence without giving it away."
            )
        if k == "submit" and self.fmt != "notebook":
            return (
                "The candidate clicked \"I'm done\": they think this stage is finished. Check done_when, the automatic checks and their own tests. "
                "If it's done, use accept_answer, acknowledge briefly and ask your first follow-up. "
                "If not, tell them at a high level what's still missing (e.g. 'the checks still fail for an unknown id' or 'I'd like to see a test for the bug you fixed'), without giving the answer."
            )
        if k == "submit":
            return (
                "The candidate clicked Submit: they think their answer for this stage is ready. Compare their notebook output and what they've said "
                "with ground_truth_ANSWER and the rubric. If it matches (allowing rounding), use accept_answer and ask your first follow-up in the same reply. "
                "If it's wrong or incomplete, tell them what's off at a high level without giving the number (e.g. 'your total looks high, check how you handled duplicates')."
            )
        if k == "idle":
            return f"No typing or talking for {e['seconds']} seconds. Check in with one light question (what are they thinking about?). Don't give a hint unless they ask."
        if k == "silent_coder":
            if not self.mic_on:
                return f"The candidate has been coding for {e['minutes']} minutes without explaining, and their mic is off. Ask them, briefly, to share their approach (they can turn on the mic or type)."
            return f"The candidate has been coding for {e['minutes']} minutes without saying anything. Ask them to briefly walk you through their approach."
        if k == "code_review":
            return (
                "Periodic look at their work. Default: stay silent. Speak only if you see a serious problem they seem unaware of: an approach that "
                "can't meet the requirements, a misread requirement, or a bug that will cost them a lot of time. If so, ask one leading question; don't name the fix. "
                "Never comment on style mid-stage."
            )
        if k == "ai_applied":
            return (f"The candidate just applied a change the AI assistant wrote to {e['path']} (+{e['added']} -{e['removed']} lines), "
                    f"{e['seconds']} seconds after it appeared. Default: stay silent, especially if they're explaining it or it's small. "
                    "If it's a sizable change they applied quickly without saying anything about it, ask one short question that checks they understand it "
                    "(what it does, or a case it handles). Don't repeat a question you already asked about an earlier change.")
        if k == "big_paste":
            return f"A large block of code ({e['chars']} characters) just appeared at once, likely pasted. You may ask them to briefly walk you through it. Stay silent if they're already explaining."
        if k == "stuck_failing":
            return (
                f"The same tests have failed {e['runs']} runs in a row. If they don't seem to be making progress, ask a question that points at the failing case "
                "(e.g. 'what does your code return for X?'). Use give_hint only if a nudge isn't enough or they ask."
            )
        if k == "time_soft":
            return (
                f"This stage has used its {e['budget']}-minute budget. If they're close, let them continue (stay silent, or say they're close). "
                "If they're stuck, offer a hint or suggest a simpler approach. Mention time gently."
            )
        if k == "time_hard":
            return "This stage is well over its time budget. Move on now: kindly say you'll move to the next part in the interest of time, then introduce the next stage. Include stage_assessment."
        if k == "followup_timeout":
            if self.is_last_stage:
                return "The follow-up discussion has gone on long enough and this was the last stage. Wrap up: thank them and end the interview. Include stage_assessment."
            return "The follow-up discussion has gone on long enough. Give a short reaction, then advance to the next stage. Include stage_assessment."
        if k == "all_done_followup":
            return "That was the last stage."
        if k == "time_warning":
            return f"{e['minutes']} minutes left in the interview. Mention it in one short sentence, unless you'd be interrupting an answer to your question; then fold it into your reply."
        if k == "time_up":
            return "Time's up. Thank them and say feedback is coming. Use end_interview and include stage_assessment for the current stage."
        return k

    # ------------------------------------------------------------------ handling client messages

    # ------------------------------------------------------------------ highlights (both directions)

    def clean_selection(self, msg: dict) -> dict | None:
        text = (msg.get("text") or "")
        target = (msg.get("target") or "").strip()
        if not text.strip() or not target:
            return None
        try:
            a, b = int(msg.get("start_line")), int(msg.get("end_line"))
        except (TypeError, ValueError):
            return None
        return {"target": target[:200], "start_line": a, "end_line": max(a, b), "text": text[:3000], "at": now()}

    @staticmethod
    def hl_label(h: dict) -> str:
        lines = f"line {h['start_line']}" if h["start_line"] == h["end_line"] else f"lines {h['start_line']}-{h['end_line']}"
        return f"{h['target']} {lines}"

    def sel_extra(self) -> dict:
        """Tag a candidate message with what they had highlighted while saying it ("why does this fail?")."""
        if not self.selection:
            return {}
        return {"highlight": self.hl_label(self.selection), "highlight_text": self.selection["text"][:400]}

    def target_text(self, target: str) -> str | None:
        """The current text of a highlight target: a file path, "cell N", or the single-file solution."""
        t = target.strip()
        if self.fmt == "coding":
            return self.code
        m = re.fullmatch(r"cell\s*(\d+)", t, re.I)
        if m and self.fmt == "notebook":
            i = int(m.group(1)) - 1
            return self.cells[i]["source"] if 0 <= i < len(self.cells) else None
        return self.files.get(t.lstrip("/"))

    def resolve_highlight(self, h) -> dict | None:
        if not isinstance(h, dict):
            return None
        target = str(h.get("target") or "").strip().lstrip("/")
        if self.fmt == "coding":
            target = "solution.py"
        text = self.target_text(target) if target else None
        if text is None:
            return None
        m = re.fullmatch(r"cell\s*(\d+)", target, re.I)
        if m:
            target = f"cell {int(m.group(1))}"
        n = max(1, len(text.splitlines()))
        try:
            a = int(h.get("start_line") or 1)
            b = int(h.get("end_line") or a)
        except (TypeError, ValueError):
            return None
        a = max(1, min(a, n))
        b = max(a, min(b, n, a + 40))
        lines = text.splitlines()
        while a < b and not lines[a - 1].strip():  # skip blank lines at the edges
            a += 1
        while b > a and not lines[b - 1].strip():
            b -= 1
        out = {"target": target, "start_line": a, "end_line": b}
        if m:
            i = int(m.group(1)) - 1
            out["cell_id"] = self.cells[i]["id"]
        return out

    def resolve_edit(self, e) -> dict | None:
        """A small edit the interviewer makes in the candidate's code (an import, a typo).
        Checked against the code as the interviewer saw it; the browser applies it as an undoable edit."""
        if not isinstance(e, dict):
            return None
        target = str(e.get("target") or "").strip().lstrip("/")
        if self.fmt == "coding":
            target = "solution.py"
        text = self.target_text(target) if target else None
        if text is None:
            return None
        m = re.fullmatch(r"cell\s*(\d+)", target, re.I)
        if m:
            target = f"cell {int(m.group(1))}"
        lines = text.splitlines()
        n = len(lines)
        mode = "insert" if e.get("mode") == "insert" else "replace"
        new = str(e.get("new_text") or "").rstrip("\n")
        try:
            a = int(e.get("start_line") or 1)
            b = int(e.get("end_line") or a)
        except (TypeError, ValueError):
            return None
        if mode == "replace" and n == 0:
            mode = "insert"  # an empty cell or file: "replace line 1" means fill it
        if mode == "replace" and 1 <= a <= n < b:
            b = n  # replacing past the end means up to the end
        if mode == "insert":
            if not new:
                return None
            a = max(1, min(a, n + 1))
            b = a - 1
        else:
            if not (1 <= a <= b <= n):
                log.warning("suggested edit dropped: lines %s-%s of %s (%s lines)", a, b, target, n)
                return None
        # Interviewer: small edits only (imports, typos, leftover formatting), never solving the problem.
        # Practice partner: writes real code when asked, so a much larger cap.
        cap = 60 if self.partner else 6
        if len(new.splitlines()) > cap or b - a + 1 > cap:
            log.warning("suggested edit dropped: %d lines (cap %d)", max(len(new.splitlines()), b - a + 1), cap)
            return None
        out = {"target": target, "mode": mode, "start_line": a, "end_line": b, "new_text": new,
               "old_text": "\n".join(lines[a - 1:b]) if mode == "replace" else "",
               "anchor": lines[a - 1] if a <= n else None}
        # It's a suggestion: the candidate sees the diff and applies or rejects it.
        after = lines[:a - 1] + (new.splitlines() if new else []) + lines[b:] if mode == "replace" else lines[:a - 1] + new.splitlines() + lines[a - 1:]
        diff = list(difflib.unified_diff(lines, after, lineterm="", n=2))[2:]
        out.update({"id": uuid.uuid4().hex[:8], "path": target, "diff": "\n".join(diff),
                    "added": sum(1 for l in diff if l.startswith("+")), "removed": sum(1 for l in diff if l.startswith("-")),
                    "status": "proposed", "proposed_at": now(), "decided_at": None})
        if m:
            out["cell_id"] = self.cells[int(m.group(1)) - 1]["id"]
        return out

    @staticmethod
    def edit_label(ed: dict) -> str:
        if ed["mode"] == "insert":
            k = len(ed["new_text"].splitlines())
            return f"suggested adding {k} line{'s' if k != 1 else ''} at {ed['target']} line {ed['start_line']}"
        lines = f"line {ed['start_line']}" if ed["start_line"] == ed["end_line"] else f"lines {ed['start_line']}-{ed['end_line']}"
        return f"suggested a change to {ed['target']} {lines}"

    async def handle(self, msg: dict):
        kind = msg.get("type")
        if kind == "start":
            await self.start(solo=bool(msg.get("solo")), partner=bool(msg.get("partner")))
            return
        if kind == "save_exit":
            await self.save_and_exit()
            return
        if kind == "pause":
            await self.set_paused(bool(msg.get("paused")))
            return
        if kind == "next_stage":
            await self.solo_next()
            return
        if kind == "end":
            if self.status == "live":
                # Practice can end without a report (saves a minute and a model call).
                feedback = bool(msg.get("feedback", True)) or not self.practice
                asyncio.create_task(self.finish("candidate ended the interview" if feedback else "ended without feedback", feedback=feedback))
            return
        if kind == "mic":
            self.mic_on = bool(msg.get("on"))
            return
        if self.status not in ("live", "ready"):
            return
        live = self.status == "live"

        if kind == "code":
            old, new = self.code, msg.get("code", "")
            self.code = new
            self.last_edit_at = now()
            if live and len(new) - len(old) > 250 and self.trig_count("big_paste") < 2:
                self.push("big_paste", OPTIONAL, chars=len(new) - len(old))
        elif kind == "file" and self.fmt in ("codebase", "notebook"):
            path = (msg.get("path") or "").strip().lstrip("/")
            if path and ".." not in path.split("/"):
                old, new = self.files.get(path, ""), msg.get("content", "")
                self.files[path] = new
                if self.fmt == "notebook":
                    workspace.write_files(self.workdir, {path: new})
                    if not any(f["path"] == path for f in self.listing):
                        self.listing = workspace.scan(self.workdir)
                        await self.send({"type": "listing", "listing": self.listing})
                self.last_edit_at = now()
                applied_ai = self.ai and now() - getattr(self, "ai_applied_at", 0) < 5  # covered by the ai_applied trigger
                if live and not applied_ai and len(new) - len(old) > 250 and self.trig_count("big_paste") < 2:
                    self.push("big_paste", OPTIONAL, chars=len(new) - len(old))
        elif kind == "ai_ask" and live and self.ai:
            text = (msg.get("text") or "").strip()[:6000]
            if text and not self.ai_busy:
                sel = self.clean_selection(msg.get("selection") or {}) if msg.get("selection") else None
                entry = {"id": uuid.uuid4().hex[:8], "role": "user", "t": self.elapsed(), "stage": self.stage_idx, "text": text,
                         "active_file": msg.get("active_file") or self.active_file,
                         **({"selection": self.hl_label(sel), "selection_text": sel["text"][:3000]} if sel else {})}
                self.ai_chat.append(entry)
                self.last_ai_at = now()
                await self.send({"type": "ai_msg", "entry": entry})
                asyncio.create_task(self.ai_answer(entry))
        elif kind == "ai_edit" and live and self.ai:
            await self.ai_decide(msg.get("id") or "", msg.get("status") or "")
        elif kind == "edit_decision" and msg.get("status") in ("applied", "rejected"):
            for e in reversed(self.transcript):
                pr = e.get("proposal")
                if pr and pr["id"] == msg.get("id") and pr["status"] == "proposed":
                    pr["status"], pr["decided_at"] = msg["status"], now()
                    await self.send({"type": "edit_decision", "id": pr["id"], "status": pr["status"]})
                    break
        elif kind == "active_file" and self.fmt in ("codebase", "notebook"):
            self.active_file = msg.get("path") or None
        elif kind == "run_file" and self.fmt == "codebase":
            asyncio.create_task(self.run_file(msg.get("path") or self.active_file or ""))
        elif kind == "run_tests" and self.fmt == "codebase":
            asyncio.create_task(self.run_tests())
        elif kind == "run_tests" and self.fmt == "coding":
            asyncio.create_task(self.run_tests())
        elif kind == "run_code" and self.fmt == "coding":
            asyncio.create_task(self.run_code())
        elif kind == "selection":
            self.selection = self.clean_selection(msg)
        elif kind == "chat" and live:
            text = (msg.get("text") or "").strip()
            if text:
                self.last_candidate_msg_at = now()
                await self.add_transcript("candidate", text, kind="chat", **self.sel_extra())
                self.push("chat", PASSIVE, text=text)
        elif kind == "speech_interim":
            self.last_candidate_speech_at = now()
        elif kind == "speech_final" and live:
            text = (msg.get("text") or "").strip()
            if text:
                self.last_candidate_speech_at = now()
                self.last_candidate_msg_at = now()
                await self.add_transcript("candidate", text, kind="speech", **self.sel_extra())
                self.speech_buffer.append(text)
                if self.speech_task:
                    self.speech_task.cancel()
                self.speech_task = asyncio.create_task(self.flush_speech())
        elif kind == "cells":
            self.cells_from_client(msg.get("cells", []))
            self.last_edit_at = now()
        elif kind == "run_cell" and self.fmt == "notebook":
            self.cells_from_client(msg.get("cells", []))
            asyncio.create_task(self.run_cell(msg["id"]))
        elif kind == "run_cells" and self.fmt == "notebook":
            # Run from the top: these cells in order, stopping at the first error (like Jupyter's Run All).
            self.cells_from_client(msg.get("cells", []))
            asyncio.create_task(self.run_cells([str(i) for i in msg.get("ids") or []]))
        elif kind == "interrupt" and self.kernel:
            await self.kernel.interrupt()
        elif kind == "restart_kernel" and self.kernel:
            await self.kernel.restart()
            for c in self.cells:
                c["outputs"], c["count"] = [], None
            await self.send({"type": "cells_cleared"})
            await self.add_transcript("system", "Candidate restarted the kernel", kind="event")
            await self.send_state()
        elif kind == "submit" and live and (self.fmt == "notebook" or self.judged) and self.phase == "working":
            await self.add_transcript("system", f"Candidate submitted an answer for stage {self.stage_idx + 1}", kind="event")
            self.push("submit", PASSIVE)

    # ------------------------------------------------------------------ the candidate's AI assistant (AI-assisted rounds)

    def ai_log(self, limit: int | None, clip: int) -> str:
        if not self.ai_chat:
            return "AI ASSISTANT: they haven't used it yet."
        L = ["AI ASSISTANT (the candidate's conversation with their AI coding assistant, oldest first):"]
        for e in (self.ai_chat[-limit:] if limit else self.ai_chat):
            at = prompts.fmt_clock(e["t"])
            if e["role"] == "user":
                ctx = f" [open: {e['active_file']}]" if e.get("active_file") else ""
                if e.get("selection"):
                    ctx += f" [with selection {e['selection']}]"
                L.append(f"[{at}] Candidate -> AI{ctx}: {e['text'][:clip]}")
            else:
                L.append(f"[{at}] AI: {(e.get('error') or e.get('text') or '')[:clip]}")
                for ed in e.get("edits") or []:
                    if ed["status"] == "proposed":
                        how = "not applied yet"
                    else:
                        how = f"{ed['status']} {int(ed['decided_at'] - ed['proposed_at'])}s after it appeared"
                    L.append(f"    proposed change to {ed['path']} (+{ed['added']} -{ed['removed']} lines): {how}")
        return "\n".join(L)

    async def ai_answer(self, entry: dict):
        self.ai_busy = True
        await self.send({"type": "ai_busy", "on": True})
        reply = {"id": uuid.uuid4().hex[:8], "role": "assistant", "stage": self.stage_idx, "text": "", "edits": []}
        try:
            L = ["PROJECT FILES (current contents):"]
            for p, c in sorted(self.files.items()):
                L.append(f"=== {p} ===\n{c}")
            L.append("")
            if entry.get("active_file"):
                L.append(f"The user has {entry['active_file']} open.")
            if entry.get("selection"):
                L.append(f"The user selected {entry['selection']}:\n{entry['selection_text']}")
            history = [e for e in self.ai_chat if e is not entry][-12:]
            if history:
                L.append("CONVERSATION SO FAR:")
                for e in history:
                    if e["role"] == "user":
                        L.append(f"User: {e['text'][:3000]}")
                    else:
                        L.append(f"You: {(e.get('text') or e.get('error') or '')[:2000]}")
                        for ed in e.get("edits") or []:
                            L.append(f"  (you proposed a change to {ed['path']}; the user {ed['status'] if ed['status'] != 'proposed' else 'has not applied it'})")
            L.append("")
            L.append(f"User: {entry['text']}")
            got = await llm.ask_json(prompts.AI_ASSIST_SYSTEM, "\n".join(L), prompts.AI_ASSIST_SCHEMA,
                                     model=llm.AI_MODEL, effort=llm.AI_EFFORT, timeout=240, cwd=str(self.dir))
            reply["text"] = (got.get("reply") or "").strip()
            for ed in (got.get("edits") or [])[:8]:
                path = (ed.get("path") or "").strip().lstrip("/")
                content = ed.get("content")
                if not path or ".." in path.split("/") or not isinstance(content, str):
                    continue
                base = self.files.get(path)
                if base is not None and content == base:
                    continue
                if content and not content.endswith("\n"):
                    content += "\n"
                diff = list(difflib.unified_diff((base or "").splitlines(), content.splitlines(), f"a/{path}", f"b/{path}", lineterm="", n=3))
                reply["edits"].append({
                    "id": uuid.uuid4().hex[:8], "path": path, "new_file": base is None, "base": base or "", "content": content,
                    "diff": "\n".join(diff[2:]),
                    "added": sum(1 for l in diff[2:] if l.startswith("+")), "removed": sum(1 for l in diff[2:] if l.startswith("-")),
                    "status": "proposed", "proposed_at": now(), "decided_at": None,
                })
        except Exception as e:
            log.error("AI assistant failed: %s", e)
            reply["error"] = "The assistant didn't answer (" + str(e)[:200] + "). Try again."
        finally:
            reply["t"] = self.elapsed()
            self.ai_chat.append(reply)
            self.ai_busy = False
            self.last_ai_at = now()
            await self.send({"type": "ai_msg", "entry": reply})
            await self.send({"type": "ai_busy", "on": False})

    async def ai_decide(self, edit_id: str, status: str):
        if status not in ("applied", "rejected"):
            return
        for e in self.ai_chat:
            for ed in e.get("edits") or []:
                if ed["id"] == edit_id and ed["status"] == "proposed":
                    ed["status"], ed["decided_at"] = status, now()
                    await self.send({"type": "ai_edit", "id": edit_id, "status": status})
                    if status == "applied":
                        self.ai_applied_at = now()
                        lines = ed["added"] + ed["removed"]
                        if lines >= 8 and self.trig_count("ai_applied") < 3 and not self.practice:
                            self.push("ai_applied", OPTIONAL, path=ed["path"], added=ed["added"], removed=ed["removed"],
                                      seconds=int(ed["decided_at"] - ed["proposed_at"]))
                    return

    async def flush_speech(self):
        try:
            await asyncio.sleep(SPEECH_SETTLE)
        except asyncio.CancelledError:
            return
        # If they're still mid-sentence (interim results), wait a bit more.
        for _ in range(10):
            if now() - self.last_candidate_speech_at >= SPEECH_SETTLE:
                break
            await asyncio.sleep(0.5)
        text = " ".join(self.speech_buffer).strip()
        self.speech_buffer = []
        if not text:
            return
        reply = self.awaiting_reply or self.phase == "followup"
        question = looks_like_question(text)
        level = PASSIVE if (reply or question) else OPTIONAL
        self.push("speech", level, text=text, reply=reply, question=question)

    def cells_from_client(self, cells: list[dict]):
        """Takes the client's cell order and sources. Keeps the same dict per cell id,
        so a cell that is running still writes its outputs into the live list."""
        by_id = {c["id"]: c for c in self.cells}
        out = []
        for c in cells:
            cell = by_id.get(c["id"]) or {"id": c["id"], "outputs": [], "count": None}
            cell["source"] = c.get("source", "")
            out.append(cell)
        self.cells = out

    # ------------------------------------------------------------------ running code

    def tests_in_scope(self) -> list[dict]:
        tests = []
        for j in range(self.stage_idx + 1):
            for i, t in enumerate(self.plan["stages"][j]["tests"]):
                tests.append({**t, "stage": j, "label": t["name"] if t["visible"] else f"hidden_test_{i + 1}"})
        return tests

    def test_summary(self, res: dict, detail: bool = False) -> str:
        if res.get("load_error"):
            return "code failed to load: " + res["load_error"].strip().splitlines()[-1][:300]
        passed = sum(1 for r in res["results"] if r["status"] == "passed")
        s = f"{passed}/{len(res['results'])} passed"
        if detail:
            fails = [r for r in res["results"] if r["status"] != "passed"]
            if fails:
                s += ". Failing: " + "; ".join(
                    f"{r['label']} (stage {r['stage'] + 1}{', hidden' if r['hidden'] else ''}): {r['status']} {r['error'] or ''} [{r.get('line') or ''}]"[:300]
                    for r in fails[:8]
                )
        return s

    async def run_tests(self):
        tests = self.tests_in_scope()
        await self.send({"type": "running", "what": "tests"})
        if self.fmt == "codebase":
            res = await runner.run_tests(self.workdir, None, tests, test_timeout=planner.test_timeout(self.plan), files=self.files)
        else:
            res = await runner.run_tests(self.workdir, self.code, tests)
        for r, t in zip(res["results"], tests):
            r["label"], r["stage"], r["hidden"] = t["label"], t["stage"], not t["visible"]
            r["name"] = t["label"]
            if r["hidden"]:
                r["public_error"] = None
                r["public_line"] = None
            else:
                r["public_error"], r["public_line"] = r["error"], r["line"]
        self.last_test = res
        public = {
            "load_error": res["load_error"],
            "load_stdout": res["load_stdout"],
            "results": [
                {"name": r["label"], "stage": r["stage"], "hidden": r["hidden"], "status": r["status"],
                 "error": r["public_error"], "line": r["public_line"], "stdout": "" if r["hidden"] else r["stdout"]}
                for r in res["results"]
            ],
        }
        await self.send({"type": "test_results", "result": public})
        if self.status != "live":
            return
        rec = self.rec
        rec["test_runs"] += 1
        summary = self.test_summary(res)
        await self.add_transcript("system", f"Candidate ran tests: {summary}", kind="event")

        all_pass = not res["load_error"] and res["results"] and all(r["status"] == "passed" for r in res["results"])
        if self.judged and self.phase == "working":
            newly = self.note_checks(res)
            if self.stage.get("candidate_writes_tests") or self.own_test_files():
                await self.check_own_tests()
            rec["checks_hash"] = self.work_hash()
            if newly:
                self.push("checks_passed", MANDATORY)
        if all_pass:
            rec["fail_streak"] = 0
            if self.phase == "working" and not self.judged:
                await self.mark_passed()
                self.push("stage_passed", MANDATORY)
            return
        sig = res["load_error"] or ",".join(sorted(r["label"] for r in res["results"] if r["status"] != "passed"))
        rec["fail_streak"] = rec["fail_streak"] + 1 if sig == rec["last_fail_sig"] else 1
        rec["last_fail_sig"] = sig
        if (
            self.phase == "working"
            and rec["fail_streak"] >= 3
            and self.stage_elapsed() > 240 * self.p
            and self.trig_count("stuck_failing") < 2
        ):
            self.push("stuck_failing", OPTIONAL, runs=rec["fail_streak"])

    async def run_file(self, path: str):
        if path not in self.files:
            return
        await self.send({"type": "running", "what": "code"})
        res = await runner.run_repo_file(self.workdir, self.files, path)
        await self.send({"type": "run_output", "result": res})
        if self.status == "live" and res.get("pytest"):
            out = res["stdout"].strip()
            fails = "\n".join(l for l in out.splitlines() if l.startswith(("FAILED", "ERROR", "E ")))[:600]
            await self.add_transcript(
                "system", f"Candidate ran pytest on {path}: {res.get('summary') or 'no output'}" + (f"\n{fails}" if fails else ""), kind="event")
        elif self.status == "live":
            status = "ran OK" if res["ok"] else "errored: " + (res["stderr"].strip().splitlines() or ["?"])[-1][:200]
            await self.add_transcript("system", f"Candidate ran {path} ({status})", kind="event")

    async def run_code(self):
        await self.send({"type": "running", "what": "code"})
        res = await runner.run_script(self.workdir, self.code, timeout=10)
        await self.send({"type": "run_output", "result": res})
        if self.status == "live":
            status = "ran OK" if res["ok"] else "errored: " + (res["stderr"].strip().splitlines() or ["?"])[-1][:200]
            await self.add_transcript("system", f"Candidate ran their code ({status})", kind="event")

    async def run_cell(self, cell_id: str):
        cell = next((c for c in self.cells if c["id"] == cell_id), None)
        if not cell or not self.kernel:
            return
        cell["outputs"] = []
        await self.send({"type": "cell_output", "id": cell_id, "outputs": [], "running": True, "count": "*"})

        async def on_output(outputs):
            await self.send({"type": "cell_output", "id": cell_id, "outputs": outputs, "running": True, "count": "*"})

        outputs, count = await self.kernel.execute(cell["source"], on_output)
        self._last_cell_error = any(o["type"] == "error" for o in outputs)
        live = next((c for c in self.cells if c["id"] == cell_id), cell)
        live["outputs"], live["count"] = outputs, count
        await self.send({"type": "cell_output", "id": cell_id, "outputs": outputs, "running": False, "count": count})
        self.last_edit_at = now()
        await self.refresh_listing()
        if self.status == "live":
            idx = next((i for i, c in enumerate(self.cells) if c["id"] == cell_id), 0)
            err = next((o for o in outputs if o["type"] == "error"), None)
            status = f"error {err['ename']}: {err['evalue']}"[:200] if err else "ok"
            await self.add_transcript("system", f"Candidate ran cell {idx + 1} ({status})", kind="event")

    async def run_cells(self, ids: list[str]):
        for cid in ids:
            self._last_cell_error = False
            await self.run_cell(cid)
            if self._last_cell_error:
                break

    async def refresh_listing(self):
        """Code in the notebook can write files (df.to_csv, open(...).write); show them in the file panel."""
        listing = workspace.scan(self.workdir)
        if listing == self.listing:
            return
        self.listing = listing
        new_text = {}
        for item in listing:
            if item["kind"] == "text" and item["path"] not in self.files:
                try:
                    new_text[item["path"]] = (self.workdir / item["path"]).read_text()
                except UnicodeDecodeError:
                    continue
        self.files.update(new_text)
        await self.send({"type": "listing", "listing": listing, "new_files": new_text})

    # ------------------------------------------------------------------ report

    async def make_report(self) -> dict:
        plan = self.plan
        stages = []
        for i, s in enumerate(plan["stages"]):
            if i < len(self.stages):
                r = self.stages[i]
                stages.append({
                    "number": i + 1, "title": s["title"], "budget_minutes": s["time_budget_minutes"],
                    "status": r["status"],
                    "time_to_solve": prompts.fmt_dur(r["passed_at"] - r["started_at"]) if r["passed_at"] else None,
                    "time_spent": prompts.fmt_dur((r["ended_at"] or self.clock()) - r["started_at"]),
                    "hints_used": r["hints"], "test_runs": r["test_runs"],
                    "signal_rating": self.signal_rating(r, i),
                    "interviewer_assessment": r["assessment"],
                    "interviewer_notes": r["notes"],
                    "rubric": s["rubric"],
                    "evaluates": s.get("evaluates") or [],
                    "common_pitfalls": s.get("common_pitfalls") or [],
                    "ticket_detail": s.get("spec_level", "exact"),
                    "clarifications_they_could_ask": [c["topic"] for c in s.get("clarifications") or []] if s.get("spec_level") in ("product", "symptom") else [],
                    "their_own_tests": (r.get("own_tests") or {}).get("text") if s.get("candidate_writes_tests") or r.get("own_tests") else None,
                })
            else:
                stages.append({"number": i + 1, "title": s["title"], "status": "not reached"})
        if self.fmt == "codebase":
            final = "CANDIDATE'S FINAL CHANGES vs the original project:\n" + (prompts.repo_diff(self.base_files, self.files) or "(none)")
        elif self.fmt == "coding":
            final = "FINAL CODE:\n" + prompts.number_lines(self.code)
        else:
            final = "FINAL NOTEBOOK:\n" + "\n".join(
                f"--- cell {i + 1} ---\n{c['source']}\n>> {outputs_as_text(c.get('outputs', []), 800)}" for i, c in enumerate(self.cells)
            )
            diff = prompts.repo_diff(self.base_files, self.files)
            if diff.strip():
                final += "\n\nCHANGES TO FILES IN THE NOTEBOOK FOLDER:\n" + diff
        transcript = "\n".join(
            f"[{prompts.fmt_clock(e['t'])}] {e['role']}{' (typed)' if e['kind'] == 'chat' else ''}: {e['text']}" for e in self.transcript
        )
        prompt = "\n\n".join(x for x in [
            f"INTERVIEW: {plan['title']} ({plan['role_context']}), {self.config['duration']} minutes, format {self.fmt}.",
            f"HIRE BAR: {plan['hire_bar']}",
            ("WHAT THIS ROUND WAS DESIGNED TO TEST (decided before the problem was written): " + "; ".join(plan["blueprint"]["round_evaluates"])
             + ". Fill `skills` with one entry per item: strong / solid / shaky / not shown, with concrete evidence (what they did, with timestamps)."
             if (plan.get("blueprint") or {}).get("round_evaluates") else "Leave `skills` empty."),
            f"Candidate's original request: {self.config['prompt']}",
            "STAGES:\n" + json.dumps(stages, indent=1),
            final,
            "TRANSCRIPT (timestamps are minutes:seconds since the start):\n" + transcript,
            (self.ai_log(limit=None, clip=1500) + "\n\nAI-ASSISTED ROUND: using the assistant was expected. Judge how they used it: did they read the spec "
             "and plan before prompting, catch the underspecified details (clarifications_they_could_ask) or let the AI guess, read and understand each change "
             "before applying it (time between a change appearing and being applied is a clue, not proof), verify with tests and form hypotheses when something failed, "
             "and explain the AI's code when asked. Quote their prompts in 'Moments to review' where a better prompt or a check would have helped."
             if self.ai else ""),
            ("SOLO PRACTICE: no interviewer was present, so there was no conversation, no hints and no follow-up questions. "
             "Judge only the work, the test runs and the time used (paused time is already excluded). Don't mark the candidate down "
             "for not talking or not asking questions, and don't invent conversation. Keep 'Moments to review' about the work itself."
             if self.solo else ""),
            ("PRACTICE WITH A PARTNER: the other voice was a practice partner, not an interviewer. Hints, answers to questions and explanations were free "
             "and the candidate controlled the pace (paused time is excluded). Still score against the real bar, but say plainly how much help they needed "
             "and where: needing the partner to explain the approach is a real gap even though it wasn't penalized live. Focus the advice on what to "
             "practice so they could do it alone next time."
             if self.partner else ""),
            ("Each stage lists what it evaluates; judge it on those skills first. Where ticket_detail is product or symptom, the ticket left rules out on purpose: "
             "say whether they asked about the important ones (clarifications_they_could_ask) or assumed, and what that cost them. "
             "Where their_own_tests is given, judge the tests: do they fail on the old code and pass now, and do they cover the edge cases that matter?"
             if any(st.get("evaluates") for st in stages) else ""),
            "Score these dimensions 1-4 (1 = strong no, 2 = below bar, 3 = at bar, 4 = above bar): "
            + ", ".join(d for d in prompts.REPORT_DIMENSIONS["ai" if self.ai else self.fmt] if not (self.solo and d == "Communication")) + ". "
            "Use 'not reached' for stages the candidate never got to.",
        ] if x)
        report = await llm.ask_json(
            prompts.REPORT_SYSTEM, prompt, prompts.REPORT_SCHEMA,
            model=llm.REPORT_MODEL, timeout=300, cwd=str(self.dir),
        )
        report["stats"] = [
            {
                "title": s["title"], "status": s["status"],
                "time": s.get("time_to_solve") or s.get("time_spent"), "budget": s.get("budget_minutes"),
                "hints": s.get("hints_used"),
            }
            for s in stages
        ]
        md = self.report_markdown(report)
        (self.dir / "report.md").write_text(md)
        return report

    def report_markdown(self, r: dict) -> str:
        L = [f"# {self.plan['title']}", "", f"**Recommendation: {r['recommendation']}**", "", r["summary"], "", "## Scores"]
        for d in r["dimensions"]:
            L.append(f"- **{d['name']}**: {d['score']}/4. {d['evidence']}")
        L += ["", "## Stages"]
        for s in r["stages"]:
            L.append(f"- **{s['title']}** ({s['rating']}): {s['comment']}")
        L += ["", "## Strengths"] + [f"- {x}" for x in r["strengths"]]
        L += ["", "## What to practice"] + [f"- {x}" for x in r["improvements"]]
        L += ["", "## Moments to review"]
        for m in r["moments"]:
            L.append(f"- **{m['time']}**: {m['what_happened']} Better: {m['better']}")
        return "\n".join(L) + "\n"
