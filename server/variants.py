"""Generate similar: a new problem from the same request that doesn't feel like a reskin.

1. gather(): every earlier problem from this request, plus how the candidate did on each (from the reports).
2. make_brief(): a model call that lists what's been tested, what hasn't, the candidate's weak spots,
   and lays out a new problem: different domain, different mechanics, one stage that drills a weak spot.
3. The plan writer follows the brief (planner.make_plan).
4. check(): name overlap counted in code, plus a model judging "would this feel like the same problem?".
   If it would, the plan is rewritten once with the overlaps listed.
"""

import json
import logging
import re
from pathlib import Path

from . import library, llm

log = logging.getLogger("livecode.variants")

COMMON_NAMES = {
    "__init__", "main", "get", "set", "add", "remove", "delete", "update", "list", "run", "load", "save", "parse",
    "to_dict", "from_dict", "__repr__", "__str__", "__eq__", "__hash__", "__len__", "_now", "now", "setup", "reset",
    "solution", "answer", "helper", "utils", "models", "errors", "service", "storage", "store", "config", "cli",
    "README", "tests", "test", "NotFound", "ValueError", "Error",
}


def _identifiers(plan: dict) -> set[str]:
    """Names a candidate would notice: packages, modules, classes, functions."""
    names: set[str] = set()
    texts = [f["content"] for f in plan.get("files", [])]
    for s in plan["stages"]:
        texts += [s.get("starter_code") or "", s.get("reference_solution") or ""]
        texts += [f["content"] for f in s.get("reference_files", [])]
    for t in texts:
        names.update(re.findall(r"^\s*(?:def|class)\s+([A-Za-z_]\w*)", t, re.M))
    for f in plan.get("files", []):
        names.update(p.removesuffix(".py") for p in f["path"].split("/"))
    return {n for n in names if n not in COMMON_NAMES and not n.startswith("test_") and len(n) > 2}


def _report_of(attempt: dict) -> dict | None:
    sd = attempt.get("session_dir")
    if not sd:
        return None
    f = Path(sd) / "session.json"
    try:
        rep = json.loads(f.read_text()).get("report") or {}
    except (OSError, json.JSONDecodeError):
        return None
    if not rep or rep.get("error"):
        return None
    return {
        "recommendation": rep.get("recommendation"),
        "dimension_scores": {d["name"]: d["score"] for d in rep.get("dimensions", [])},
        "stage_ratings": [f"{s['title']}: {s['rating']}" for s in rep.get("stages", [])],
        "improvements": rep.get("improvements", [])[:8],
    }


def _days(ts: float) -> int:
    import time
    return max(0, int((time.time() - ts) // 86400))


STALE_DAYS = 7  # default; coverage older than this (made and last practiced) may be tested again. The dialog can change it.


def _stale_days(variant: dict) -> int:
    try:
        return max(0, int((variant.get("options") or {}).get("stale_days", STALE_DAYS)))
    except (TypeError, ValueError):
        return STALE_DAYS


def gather(pid: str) -> dict:
    """Earlier problems from the same request (oldest first) and the candidate's results on them."""
    meta = library.get_meta(pid)
    family = meta.get("family") or pid
    siblings = sorted(
        (m for m in library.list_all() if (m.get("family") or m["id"]) == family),
        key=lambda m: m["created_at"],
    )
    priors = []
    for m in siblings:
        try:
            plan = json.loads(library.plan_path(m["id"]).read_text())
        except (OSError, json.JSONDecodeError):
            continue
        last = max((a["at"] for a in m.get("attempts", [])), default=None)
        priors.append({
            "id": m["id"],
            "made_days_ago": _days(m["created_at"]),
            "last_practiced_days_ago": _days(last) if last else None,
            "title": plan["title"],
            "format": plan["format"],
            "interviewer_name": plan.get("interviewer_name", ""),
            "overview": plan["overview"][:1500],
            "files": [f["path"] for f in plan.get("files", [])],
            "stages": [
                {"kind": s.get("kind", ""), "title": s["title"], "prompt": s["prompt_markdown"][:900]}
                for s in plan["stages"]
            ],
            "identifiers": sorted(_identifiers(plan))[:150],
            "attempts": [r for r in (_report_of(a) for a in m.get("attempts", [])) if r],
            "research": plan.get("research"),
        })
    return {"priors": priors}


# ---------------------------------------------------------------- step 2: the brief

BRIEF_SYSTEM = """You plan the NEXT practice interview problem for a candidate who has already done one or more problems generated from the same request. The usual failure: the second problem is the first one reskinned. Same shape, same kind of bugs, a synonym domain. The candidate notices immediately and learns nothing new. Your job is to prevent that, while still matching the request (company, role, round type, format, length).

WORK THROUGH THIS
Each earlier problem is marked RECENT or STALE (made and last practiced longer ago than the cutoff the candidate set). Only RECENT coverage counts as "already done"; STALE coverage may be tested again. The candidate also picked a mode (CLOSE, BALANCED, VERY DIFFERENT) at the top of the prompt: where the mode says something different from the rules below, the mode wins.

1. coverage_so_far: list concretely what the earlier problems already tested. Mark items from STALE problems with "(stale)". Name the domain and data model, each bug's mechanic (e.g. "swapped positional arguments", "search index not updated on edit/delete"), each feature's shape (e.g. "follow + paginated merged feed"), the algorithms and data structures, and the stage order.
2. untested: what this round type tests (use the research: process, evaluation focus, reported questions with their weights, plus the request) that the earlier problems did NOT touch. Be specific.
3. weak_spots: from the attempt reports (lines starting "Attempt": stage ratings, low dimension scores, "What to practice"), the 1-3 skills the candidate most needs to practice, phrased as habits (e.g. "writes a failing test before fixing a bug"). REQUIRED whenever any earlier problem has an Attempt line, even if other problems were not attempted. Empty only if there are no Attempt lines at all.
4. Then design the new problem:
   - domain: a different product area AND a different data model from every earlier problem. A synonym is not different ("Q&A board" vs "forum" vs "comment threads" are the same). If the company limits the product area, pick a different subsystem with different entities (e.g. for a Q&A company after a voting/search problem: notifications digest batching, a rate limiter for API keys, a draft autosave/merge service, an ads budget pacer).
   - based_on: which reported question (prefer a high-weight one not used by earlier problems), or "none fits; designed from the evaluation focus".
   - stages: the new stage list. If weak_spots is not empty and the candidate wants them drilled, exactly one stage must have a `why` starting with "weak spot:". Each has kind, a concrete idea, the skill it tests, and why it's here: "untested: ...", or "weak spot: ...". Rules:
     * At most ONE stage may target a weak spot, and it must test the same skill in a completely different disguise (a different bug mechanic or feature that exercises the same habit). Don't repeat the earlier bug or feature itself.
     * Every other stage tests something in `untested`, or a mechanic not used before. No bug mechanic from coverage_so_far may come back except in the weak-spot stage.
     * Change the shape too, where the format allows: a different stage order (e.g. start with a feature, or a bug that needs a reproduction from a log line), a different kind of feature (e.g. a state machine, a batching job, a migration/backfill, a CLI command, an API with validation) and a different main data structure.
   - must_avoid: specific names, entities, bug mechanics, phrases and ticket styles from earlier problems that must not reappear (including the interviewer's name and issue numbers).
   - difficulty: same, harder, or easier than the earlier problems, with a one-line reason based on the attempts (harder if they did well, otherwise similar).
   - pitch: one or two plain sentences shown to the candidate before starting: what is new in this problem and which weak spot it drills. Don't give away the bugs or the answers.
Keep everything concrete. No filler."""

BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "coverage_so_far": {"type": "array", "items": {"type": "string"}},
        "untested": {"type": "array", "items": {"type": "string"}},
        "weak_spots": {"type": "array", "items": {"type": "string"}},
        "domain": {"type": "string"},
        "based_on": {"type": "string"},
        "stages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "idea": {"type": "string"},
                    "skill": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["kind", "idea", "skill", "why"],
            },
        },
        "must_avoid": {"type": "array", "items": {"type": "string"}},
        "difficulty": {"type": "string"},
        "pitch": {"type": "string"},
    },
    "required": ["coverage_so_far", "untested", "weak_spots", "domain", "based_on", "stages", "must_avoid", "difficulty", "pitch"],
}


def _priors_text(priors: list[dict], stale_days: int = STALE_DAYS) -> str:
    out = []
    for i, p in enumerate(priors, 1):
        when = f"made {p.get('made_days_ago', 0)} days ago"
        if p.get("last_practiced_days_ago") is not None:
            when += f", last practiced {p['last_practiced_days_ago']} days ago"
        recent = min(d for d in (p.get("made_days_ago", 0), p.get("last_practiced_days_ago")) if d is not None)
        stale = " [STALE: untouched for %d+ days, its coverage may be tested again]" % stale_days if recent >= stale_days else " [RECENT]"
        lines = [f"=== EARLIER PROBLEM {i}: {p['title']} (format {p['format']}, interviewer {p['interviewer_name']}; {when}){stale} ==="]
        lines.append(f"Overview: {p['overview']}")
        if p["files"]:
            lines.append("Files: " + ", ".join(p["files"]))
        for j, s in enumerate(p["stages"], 1):
            lines.append(f"Stage {j} [{s['kind']}] {s['title']}: {s['prompt']}")
        if p["identifiers"]:
            lines.append("Names used: " + ", ".join(p["identifiers"]))
        if p["attempts"]:
            for k, a in enumerate(p["attempts"], 1):
                lines.append(f"Attempt {k}: {a['recommendation']}; scores {json.dumps(a['dimension_scores'])}; stages: {'; '.join(a['stage_ratings'])}")
                lines.append("  What to practice: " + " | ".join(a["improvements"]))
        else:
            lines.append("Not attempted yet.")
        out.append("\n".join(lines))
    return "\n\n".join(out)


def _research_text(r: dict | None) -> str:
    if not r:
        return "RESEARCH: none."
    qs = sorted(r.get("reported_questions", []), key=lambda q: -q["weight"])
    lines = [
        f"RESEARCH: {r['company']} / {r['role']} / {r['round']}",
        f"Process: {r['interview_process']}",
        f"What interviewers evaluate: {r['evaluation_focus']}",
        "Reported questions (weight 5 = same company and role):",
    ]
    lines += [f"- [w{q['weight']}] {q['summary']}" for q in qs[:20]]
    return "\n".join(lines)


MODES = {
    "close": """THE CANDIDATE CHOSE: CLOSE. They want to practice the SAME skills again, so they get a second rep at what the earlier problems tested.
- Keep the round shape and the skills: the same kinds of bug mechanics and feature shapes (e.g. another stale-index bug, another paginated merge), and a similar stage order and difficulty.
- Change everything concrete: a different domain and data model, different names and code, different specific bugs (same category, a new instance in new code). It must not be a copy: no reused names, entities, ticket text or identical bug lines.
- untested and weak_spots still matter, but only as a tiebreak.""",
    "balanced": """THE CANDIDATE CHOSE: BALANCED (the default).
- New domain and data model. Each stage tests something untested or a mechanic not used in RECENT problems. Coverage from STALE problems may come back.
- If weak spots exist and the candidate wants them drilled, exactly one stage drills one in a new disguise.""",
    "different": """THE CANDIDATE CHOSE: VERY DIFFERENT. They want as much new ground as possible.
- New domain, data model, stage order, bug mechanics, feature shapes and main data structures. Avoid everything in coverage_so_far, even from STALE problems, unless nothing else fits the request.
- If the candidate wants weak spots drilled, one stage may drill one, with a completely new mechanic.""",
}


def options_text(opts: dict) -> str:
    mode = opts.get("similarity", "balanced")
    lines = [MODES.get(mode, MODES["balanced"])]
    lines.append("Drill weak spots: " + ("YES, include exactly one weak-spot stage if weak_spots is not empty." if opts.get("weak_spots", True)
                                         else "NO. Leave weak_spots listed, but no stage needs to target them."))
    if (opts.get("notes") or "").strip():
        lines.append(f"THE CANDIDATE'S OWN REQUEST FOR THIS ONE (follows the mode above but outranks your other choices): {opts['notes'].strip()}")
    return "\n".join(lines)


async def make_brief(config: dict, variant: dict, research: dict | None, cwd: str) -> dict | None:
    prompt = "\n\n".join([
        options_text(variant.get("options") or {}),
        f"REQUEST: {config['prompt']}\nCompany: {config.get('company') or '-'}\nRole: {config.get('role') or '-'}\n"
        f"Format: {config.get('format')}\nLength: {config['duration']} minutes",
        _research_text(research),
        _priors_text(variant["priors"], _stale_days(variant)),
    ])
    try:
        return await llm.ask_json(BRIEF_SYSTEM, prompt, BRIEF_SCHEMA, model=llm.TURN_MODEL, effort="medium", timeout=240, cwd=cwd)
    except Exception as e:
        log.warning("variant brief failed: %s", e)
        return None


def brief_for_writer(brief: dict | None, variant: dict) -> str:
    """The section added to the plan writer's prompt."""
    if not brief:
        # Fallback: at least list what exists.
        lines = ["PROBLEMS ALREADY GENERATED FROM THIS REQUEST. Write a clearly different one: different domain, data model, bug mechanics, feature shapes and names."]
        lines += [f"- {p['title']}: " + "; ".join(s["title"] for s in p["stages"]) for p in variant["priors"]]
        return "\n".join(lines)
    stages = "\n".join(f"  {i}. [{s['kind']}] {s['idea']} (tests: {s['skill']}; {s['why']})" for i, s in enumerate(brief["stages"], 1))
    mode = (variant.get("options") or {}).get("similarity", "balanced")
    goal = {
        "close": "The candidate asked for a CLOSE variant: the same skills and kinds of tasks again, in new code with a new domain and names. It must not be a copy.",
        "balanced": "The new problem must not feel like a reskin of an earlier one.",
        "different": "The candidate asked for something VERY DIFFERENT. Nothing should feel familiar.",
    }.get(mode, "")
    notes = (variant.get("options") or {}).get("notes", "").strip()
    return f"""THIS IS A NEW VARIANT. The candidate already did the problems listed below, generated from this same request. Follow this brief exactly. {goal}{chr(10) + "CANDIDATE'S REQUEST FOR THIS ONE: " + notes if notes else ""}

DOMAIN AND DATA MODEL: {brief['domain']}
BASED ON: {brief['based_on']}
DIFFICULTY: {brief['difficulty']}
STAGES (keep this order and these ideas; you write the details):
{stages}
{"ALREADY TESTED (the same skills are wanted again, but as new instances in new code):" if mode == "close" else "ALREADY TESTED, DON'T REPEAT (except a weak-spot stage, in a new disguise; items marked (stale) may come back):"}
{chr(10).join('- ' + c for c in brief['coverage_so_far'])}
MUST NOT APPEAR (names, entities, mechanics, phrasing):
{chr(10).join('- ' + c for c in brief['must_avoid'])}
EARLIER PROBLEMS (for reference only): {'; '.join(p['title'] for p in variant['priors'])}"""


# ---------------------------------------------------------------- step 4: the check

CHECK_SYSTEM = """You compare a newly generated practice interview problem against problems the same candidate already did from the same request. Decide whether a candidate would feel the new one is the same problem in different clothes.

NOT overlaps (the request fixes these, so every problem shares them; never list them):
- the format, length, number of stages, company and round framing (e.g. "Quora-style practical round", "think out loud")
- the usual stage mix for the format (bug and feature tickets in a codebase round), README, tests folder, an in-memory store
- generic names: get, add, push, peek, take, all, size, flush, make, service, store, config, errors, models, utils

Overlaps, each rated:
- strong: same or synonym domain and data model (Q&A board / forum / comment threads are the same); a bug with the same specific mechanic (swapped arguments, stale index after edit/delete, off-by-one in page slicing, shared mutable default); a feature with the same shape (another "follow X, get a merged paginated feed"); a reused distinctive name (a class, package, issue number, interviewer name); a copied ticket.
- weak: a loosely related idea (both involve a limit; both involve time) that a candidate wouldn't experience as a repeat.
Earlier problems marked STALE count only for domain and distinctive names.
A stage that deliberately drills a declared weak spot may test the same SKILL; it is a strong overlap only if it uses the same specific mechanic AND setting.

too_similar = true if there is a strong domain overlap, or 2 or more strong overlaps of other kinds. Weak overlaps never make it too similar. If too_similar, write rewrite_instructions: concrete changes that remove each strong overlap.

If the prompt says MODE: CLOSE, the candidate WANTS the same skills, bug categories and stage shape again. Then only these are strong: same domain and data model, a reused distinctive name, or a copied ticket.

Also write `pitch`: one or two plain sentences for the candidate, describing what THIS new problem is and what's new compared to the earlier ones (and which weak spot it drills, if one is declared). Describe the problem as written, not a plan. Don't give away bugs or answers."""

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "overlaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"what": {"type": "string"}, "severity": {"type": "string", "enum": ["strong", "weak"]}},
                "required": ["what", "severity"],
            },
        },
        "too_similar": {"type": "boolean"},
        "rewrite_instructions": {"type": "string"},
        "pitch": {"type": "string"},
    },
    "required": ["overlaps", "too_similar", "rewrite_instructions", "pitch"],
}


def _plan_text(plan: dict) -> str:
    lines = [f"Title: {plan['title']}", f"Interviewer: {plan.get('interviewer_name', '')}", f"Overview: {plan['overview'][:1500]}"]
    if plan.get("files"):
        lines.append("Files: " + ", ".join(f["path"] for f in plan["files"]))
    for j, s in enumerate(plan["stages"], 1):
        lines.append(f"Stage {j} [{s.get('kind', '')}] {s['title']}: {s['prompt_markdown'][:900]}")
    lines.append("Names used: " + ", ".join(sorted(_identifiers(plan))[:150]))
    return "\n".join(lines)


async def check(plan: dict, variant: dict, brief: dict | None, cwd: str) -> dict:
    """{too_similar, overlaps, rewrite_instructions, name_overlap}."""
    new_names = _identifiers(plan)
    shared: set[str] = set()
    worst = 0.0
    for p in variant["priors"]:
        old = set(p["identifiers"])
        if not old or not new_names:
            continue
        common = new_names & old
        shared |= common
        worst = max(worst, len(common) / min(len(new_names), len(old)))
    result = {"too_similar": False, "overlaps": [], "rewrite_instructions": "", "name_overlap": round(worst, 2)}
    if worst >= 0.25:
        result["too_similar"] = True
        result["overlaps"].append(f"{int(worst * 100)}% of class/function/module names are reused: {', '.join(sorted(shared)[:30])}")
        result["rewrite_instructions"] = "Rename everything and use a different data model."
    weak = f"\nDeclared weak-spot stage: {[s for s in brief['stages'] if 'weak' in s['why'].lower()]}" if brief else ""
    mode = (variant.get("options") or {}).get("similarity", "balanced")
    prompt = f"MODE: {mode.upper()}\n\nNEW PROBLEM:\n{_plan_text(plan)}{weak}\n\nEARLIER PROBLEMS:\n{_priors_text(variant['priors'], _stale_days(variant))}"
    try:
        judged = await llm.ask_json(CHECK_SYSTEM, prompt, CHECK_SCHEMA, model=llm.TURN_MODEL, effort="low", timeout=180, cwd=cwd)
        result["pitch"] = judged.get("pitch", "")
        strong = [o["what"] for o in judged["overlaps"] if o.get("severity") == "strong"]
        result["overlaps"] += strong
        result["weak_overlaps"] = [o["what"] for o in judged["overlaps"] if o.get("severity") != "strong"]
        if judged["too_similar"] and strong:
            result["too_similar"] = True
            result["rewrite_instructions"] = (result["rewrite_instructions"] + " " + judged["rewrite_instructions"]).strip()
    except Exception as e:
        log.warning("variant check failed: %s", e)
    return result


def rewrite_text(plan: dict, verdict: dict) -> str:
    return (
        "\n\nYOU ALREADY WROTE THIS PLAN, BUT IT IS TOO SIMILAR TO AN EARLIER PROBLEM:\n"
        f"Title: {plan['title']}; stages: {'; '.join(s['title'] for s in plan['stages'])}\n"
        "Overlaps found:\n- " + "\n- ".join(verdict["overlaps"]) +
        f"\nWhat to change: {verdict['rewrite_instructions']}\n"
        "Write a new full plan that follows the brief and has none of these overlaps."
    )


# ---------------------------------------------------------------- history for any new problem

def past_problems_text(limit: int = 15, skip_family: str | None = None) -> str:
    """A short summary of the candidate's saved problems and how their attempts went, newest first.
    Background for the writer of ANY new problem; it decides how much to lean on it."""
    metas = sorted(library.list_all(), key=lambda m: m.get("created_at", 0), reverse=True)
    lines = []
    for m in metas:
        if skip_family and (m.get("family") or m["id"]) == skip_family:
            continue  # already described in detail by the variant brief
        try:
            plan = json.loads(library.plan_path(m["id"]).read_text())
        except (OSError, json.JSONDecodeError):
            continue
        who = ", ".join(x for x in [m.get("company"), m.get("role")] if x)
        head = f"- {plan['title']} ({m.get('format')}{', ' + who if who else ''}; made {_days(m['created_at'])} days ago"
        attempts = m.get("attempts", [])
        if attempts:
            last = max(a["at"] for a in attempts)
            head += f"; practiced {len(attempts)}x, last {_days(last)} days ago"
        lines.append(head + ")")
        if m.get("prompt"):
            lines.append("  asked for: " + " ".join(m["prompt"].split())[:200])
        lines.append("  stages: " + "; ".join(f"[{s.get('kind', '')}] {s['title']}" for s in plan["stages"]))
        reps = [r for r in (_report_of(a) for a in attempts) if r]
        if reps:
            r = reps[-1]
            weak = [k for k, v in r["dimension_scores"].items() if v <= 2]
            lines.append(f"  latest result: {r['recommendation']}"
                         + (f"; weak: {', '.join(weak)}" if weak else "")
                         + (f"; stages: {', '.join(r['stage_ratings'])}" if r["stage_ratings"] else ""))
            if r["improvements"]:
                lines.append("  to improve: " + " | ".join(str(x)[:160] for x in r["improvements"][:3]))
        if len([l for l in lines if l.startswith("- ")]) >= limit:
            break
    if not lines:
        return ""
    return ("CANDIDATE'S PAST PROBLEMS AND RESULTS (newest first). Background knowledge only, not instructions. "
            "Use it as you judge best: avoid repeating what they've already done, drill a weak spot, or deliberately "
            "give something close to an earlier problem when that style is what this company's round really tests "
            "and is worth practicing again. The candidate's request and the research come first.\n" + "\n".join(lines))
