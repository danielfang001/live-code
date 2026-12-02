"""Builds an interview plan: research -> write with claude -p -> verify by running it."""

import difflib
import json
import logging
from pathlib import Path

from . import llm, research, runner, variants, workspace

log = logging.getLogger("livecode.planner")

PLAN_SYSTEM = """You design realistic technical interview sessions for a live practice simulator. The candidate codes in Python while an AI interviewer watches, listens to them think out loud, and asks questions. You write the whole interview up front as one JSON plan. The interviewer follows it, so be concrete.

USE THE RESEARCH AND MATERIALS
- If a RESEARCH section is given, build the problem from it: prefer a close variant of the highest-weight reported question, keep the company's domain and round style, include the follow-ups real candidates reported, and reflect what that company's interviewers evaluate in the rubric. Don't copy a question you only know by name; write a full, self-consistent problem.
- If the user attached materials (job description, notes, past questions, code), they outrank the research. Read any listed files you need with the Read tool.
- Put the company's name in the title when one is given, e.g. "Stripe-style bug squash: ...".

FORMAT
- "coding": an implementation problem in a single Python file, graded by unit tests.
  - CodeSignal-style / industry coding / "practical" round, or when the request mentions levels: one small system (in-memory database, bank, file system, task scheduler, rate limiter...) built over 3-4 levels. Each level adds requirements to the same code.
  - Algorithms round / phone screen: 1-3 stages, the main problem then harder follow-ups (new constraint, scale, variant). Make it feel like a real company question with a light story, not a bare LeetCode statement.
- "codebase": a small but real multi-file Python project the candidate hasn't seen. Stages are tickets: fix reported bugs and add features. For bug squash, "work in an existing codebase", debugging, or large practical rounds.
- "notebook": data analysis in a Jupyter notebook with pandas. For data science / analytics / product analytics.

TIME
- Stage time_budget_minutes add up to about 85% of the interview duration. Later stages usually take longer.
- Size each stage so a strong candidate finishes it in about 70% of its time_budget_minutes. Count the time a real person spends, not just typing: reading the prompt, reading unfamiliar code (codebase), explaining their plan out loud, running tests, reading failures and fixing small mistakes. Several pieces that work together in one stage are fine (e.g. three related functions); just make the whole stage fit that 70%. If it doesn't fit, cut requirements rather than squeeze the budget.
- A candidate who meets the bar is expected to get through every stage, so every stage must be doable in its budget.
- Problem writers almost always underestimate. A stage that feels like 10 minutes to you takes a real strong candidate about 15 in an interview. Rough real times for a strong candidate talking out loud:
  - reading and clarifying a stage prompt: 2-3 min
  - coding: a simple method 3-5 min; each extra rule or edge case it must handle +2-3 min; a method with real logic (sorting with tie-breaks, windows, nested data) 8-12 min; one round of a failing test and a fix 3-5 min
  - codebase (a 1000-1500 line project; they skim it, they don't read every file): getting oriented from the README and file layout 6-10 min (first stage only); one bug in code they haven't read, from reproducing it and searching for where it lives to the fix passing 12-18 min; a feature touching 2-3 files plus tests 18-28 min
  - notebook: one question needing a merge or groupby and a careful look at the data 8-12 min
  - writing their own test cases, when a stage asks for them: 5-8 min
  - follow-up questions after the stage is solved, answered out loud: 2-3 min each, and they come out of the same stage budget
- Add these up for every stage, including its follow-up questions and any tests they must write, and keep each stage at or under 70% of its budget. When in doubt, remove a requirement.
- work_estimate: write each stage's sum out, item by item, using the times above, e.g. "read 2 + get oriented 6 + find the bug 6 + fix 3 + run tests 2 + 1 follow-up 2.5 = 21.5 of 30 budget (target 21)". Write it BEFORE you settle the ticket, and if the sum is over 70% of the budget, cut a requirement until it fits. One stage is one main thing: a single bug, not a bug plus a second fix; a feature with at most two edge-case rules.
- Asking the candidate to write tests is real work. Ask for it in at most one stage, and only when the round calls for it.

WHAT EACH STAGE TESTS, AND HOW MUCH THE TICKET SAYS
- A BLUEPRINT is given below. Follow it: each stage's skills (evaluates), spec_level, completion and candidate_writes_tests. Copy those four fields into the stage.
- spec_level says how much the prompt_markdown spells out. Real tickets are rarely exact, and a real ticket never tells you which helper functions to call.
  - "exact": the precise API (names, signatures, return values, errors) and acceptance criteria. Tests the skill of building exactly what a clear spec says.
  - "product": what users or the product team want, in their words, with one example. It names only the entry point the tests use (an existing function/method, or one new public name the ticket states), never the internals, helper functions, or which files to change. Edge-case rules (ties, empty input, unknown ids, limits) are left out of the ticket and go in clarifications; a strong candidate asks about them.
  - "symptom": a user complaint or bug report: what someone saw and expected, maybe a log line. No repro code, no file names, no function names unless a user would know them. The candidate reproduces it themselves.
  - "open": a judgment question with little or no code (how would you make this faster / safer / easier to extend; review this function; what breaks if X). tests: [] and completion "interviewer".
- completion says how the stage ends.
  - "tests": the stage is solved when all its tests pass (the usual for exact and most symptom stages).
  - "interviewer": the tests are only behavior checks; the interviewer decides when it is done, using done_when. Use it when part of the work can't be tested automatically: the candidate writes their own tests, makes a design choice, or answers an open question.
- done_when: one or two sentences the interviewer uses to decide the stage is finished (e.g. "checks pass, and they added a test that fails on the old code and passes now"). Required for completion "interviewer"; for "tests" write "all tests pass".
- candidate_writes_tests: true when the stage asks the candidate to write their own tests. Say in the ticket where (e.g. tests/test_feed.py), but not what each test should check. Put an example of good tests in reference_files. Don't also give them those tests.
- For product and symptom stages: tests must only call things that exist in the starting files or that the ticket names, so any reasonable design passes. Make most of those tests hidden. When a test checks a rule that is only in clarifications, name it after the rule (e.g. test_ties_keep_posting_order) so the interviewer can nudge them to ask about it.

RULES FOR ALL TESTED FORMATS (coding, codebase)
- Tests are Python snippets. Each test stands alone (creates its own objects). Use assert with a helpful message, e.g.
    got = db.get("a", "b")
    assert got is None, f"get on missing key should return None, got {got!r}"
- No randomness, no wall-clock time, no network, no files outside the project in tests. If time matters, pass timestamps as explicit integer parameters.
- Per stage: 3-6 tests, about half visible (simple examples the candidate can see) and half hidden (edge cases). Name tests descriptively in snake_case.
- When more than one answer is valid (any shortest path, any order, ties), tests must check the properties of a valid answer, never one specific output. Test exactly what the prompt promises, nothing more.
- Stage k's tests must still pass after later stages are done. Later stages only add or fix behavior.
- Your reference work is executed against your tests. Tests that fail it are deleted, so get it right.

CODING RULES
- Every stage names the class/functions the tests call, with their parameters. At spec_level "exact" it also states return values and types and what to return on errors or missing items, with 1-2 small examples. At "product" it describes the behavior in plain words with one example, and leaves the edge-case rules to clarifications.
- Tests run after the candidate's file is exec'd into a namespace, so they use names directly (no imports of the solution).
- reference_solution for stage k is the complete file passing all tests of stages 1..k.
- starter_code: stage 1 gets a minimal skeleton (signatures with `pass` or `raise NotImplementedError`, docstrings restating the contract). Later stages: usually "", or stub signatures for new methods (appended to the file).
- files: [] and reference_files: [].

AI-ASSISTED ROUND (only when the request says ai_assist / the round is AI-enabled)
- The candidate implements one feature from a written spec, in an existing codebase, with an AI chat assistant beside the editor (it sees the project files and writes code they can apply). The interviewer watches the conversation with the assistant. Format "codebase", ai_assist true.
- What it evaluates: understanding the spec rather than accepting AI output unexamined; planning before prompting; catching underspecified details; verifying (running tests, reading errors, forming hypotheses); talking through their reasoning; using the AI for implementation while staying in control.
- Stages are progressive parts of the same feature; each part builds on the previous one (part 1 the core behavior, part 2 a rule or extension that changes it, part 3 a harder interaction or scale/robustness change). Usually 2-4 parts.
- prompt_markdown for each part reads like a section of a product/engineering spec (not a bug report): goal, behavior, an example or two, the public entry point the tests call. Mostly spec_level "product" or "exact".
- Each part leaves 1-2 details underspecified ON PURPOSE (a tie, a boundary, an empty or duplicate case, rounding, what happens to existing data). Put the real answer in clarifications, and make the real answer differ from the most obvious default an AI would guess, so code that silently assumes fails a hidden test. Name that hidden test after the rule. Never hint in the ticket that the detail is missing.
- Plant one realistic pre-existing bug or trap in the starting code that one part depends on (for example a helper that mutates its input, or an off-by-one in a range used by the new feature), so verifying, not just generating, is needed. A good assistant asked only to add the feature will usually not notice it.
- Because the AI writes most code, more code per part is fine than in a normal round, but time goes to reading the spec, planning, prompting, reviewing every AI change, running tests and debugging. Real times for a strong candidate: reading and planning a part 3-5 min; each prompt plus reviewing and applying its change 3-5 min; a failing test traced to its cause 5-8 min; asking about an underspecified detail 1-2 min; follow-up question 2-3 min.
- A good follow_up_question is about the AI-written code: why it works, a case it misses, how they checked it.
- Usually completion "tests"; rubric covers comprehension, planning, verification and AI use, not only passing tests.

CODEBASE RULES
- files: the starting project, like a slice of a real team's repo. Standard library only. 12-18 files, about 1000-1500 lines in total, in one package with 2-3 subpackages (e.g. ledger/core/, ledger/storage/, ledger/reports/), each with __init__.py, plus README.md that gives the layout and how the parts fit (a map of the project, never a hint about the bugs). Most of the code has nothing to do with the tickets: other things the product does (exports, notifications, permissions, config loading, a cli.py with a main() that runs a short demo, small utils). The candidate can't read it all in the time, so they have to search and skim to find the right place; that is part of what the round tests. Files are mostly 40-150 lines of real code with real docstrings and names: no filler, no padded boilerplate, no copies of the same function. The tickets touch only a few files. It should read like code from a real team, including some mess (an unused helper, a stale TODO, two styles of doing the same thing), but no comments pointing at the bugs. A bug's cause should be findable by a sensible search or by following the call path from the symptom within a few minutes, not hidden behind layers of indirection.
- Plant the bugs in the starting files. Realistic bugs only: off-by-one in pagination or ranges, wrong comparison at a boundary, mutable default argument, cache not invalidated after an update, sorting by the wrong key or unstable tie-breaking, float rounding on money, timezone/date boundary mistakes, swallowing an exception, mutating a shared list, wrong default in a config. A bug should live in a different file from where its symptom shows up when that's natural.
- Stage order follows the blueprint. A common shape: an easier bug that teaches the codebase; then a feature; then a harder bug (possibly spanning two files) or a feature.
- Bug stage prompt_markdown reads like a bug report or GitHub issue: what the user did, expected vs actual, maybe a log line. Don't name the file or the line. At spec_level "symptom" leave out repro code too.
- Feature stage prompt_markdown reads like a ticket at its spec_level (see above). Only an "exact" ticket gives the full API and acceptance criteria. No ticket tells the candidate which existing helpers to use or which files to edit. Features should require touching 2+ files.
- Tests import from the package (e.g. `from ledger.service import LedgerService`). Each stage with tests needs at least one test that FAILS on the code as it stands before that stage (for a bug: it reproduces the bug). Open stages have no tests.
- reference_files for stage k: only the files changed in that stage, each with its FULL new content, applied on top of the starting files plus all earlier stages' reference_files.
- reference_solution: "" and starter_code: "".

NOTEBOOK RULES
- The notebook runs in a folder the candidate can browse (a file panel shows every file; CSVs open in a table preview; .log and other raw files open as plain text; .py/.md/.sql files open in an editor). Code in the notebook reads files by relative path, e.g. pd.read_csv("data/orders.csv").
- setup_code: Python that creates the dataset files in the current directory (e.g. data/orders.csv) using numpy with a fixed seed and pandas (plus the standard library). Realistic columns, 2k-50k rows, a few realistic messes relevant to the questions (nulls, duplicate rows, inconsistent casing or whitespace, an outlier, string-typed dates). Only numpy and pandas.
- The shape of the data is your choice: clean tables, messy tables, or raw files the candidate must parse first (application or gateway logs, message dumps, text exports), whatever the real round would hand over. Decide from what the candidate asked for, the research on real interviews, and any earlier problems listed (a variant brief or past attempts). If the round gives raw files, the ground truth is computed from those raw files, so parsing them wrong gives wrong answers. Must run in under 20 seconds. Create data/ with os.makedirs. Several related tables (e.g. users.csv, orders.csv, events.csv joined by id) are more realistic than one.
- If the materials say the candidate attached data files that are already in data/, build the questions on THAT data: use their real columns, and compute the ground truth from it. Never overwrite or regenerate those files; setup_code may be "" or only create extra tables that join to them.
- files: optional supporting files placed next to the notebook, as {path, content}. Use them when they make the round more realistic, for example: data/README.md (a data dictionary); queries/weekly_revenue.sql (a query to translate or check); a small helper module such as metrics.py or pipeline/clean.py that the candidate imports (`from metrics import retention`), which may contain a planted bug or a function to finish. Otherwise files: []. Never put dataset rows in files; data comes from setup_code or the attachments.
- If a stage asks the candidate to fix or extend a helper module, put that module's full corrected content in that stage's reference_files (same rules as codebase: full new content, applied on top of earlier stages). The stage's reference_solution runs with those changes applied.
- overview lists each file and its columns with a one-line meaning.
- Each stage is one question. Typical arc: load + clean + sanity checks, then a precisely defined metric, then a segmented / cohort / funnel analysis, then an insight or recommendation.
- prompt_markdown defines every metric precisely enough that there is one correct number.
- reference_solution reads the files and assigns the answer to ANSWER (a number rounded to 4 decimals, a small dict, or a short list). For open-ended stages, compute supporting numbers into ANSWER as a dict.
- tests: [], starter_code: "". reference_files: [] unless the stage changes a helper file.

EVERY STAGE ALSO NEEDS
- clarifications: 3-6 answers to questions a strong candidate would ask, as {"topic", "answer"}.
- hints: exactly 3, escalating: a nudge question, then a pointer to the right idea (for bugs: the right area/file), then nearly the approach. Never full code.
- follow_up_questions: 1 question for after the stage is solved (2 only on the last stage) (complexity, tradeoffs, scaling, how they'd prevent this bug from coming back, what they'd test).
- rubric: concrete "exceeds" / "meets" / "below" for this stage.
- common_pitfalls: mistakes to watch for.

ALSO
- interviewer_name: a first name.
- hire_bar: one or two sentences on what passing looks like for this role. Passing means finishing all stages at good quality within the time.
- overview: what the candidate sees before starting (markdown): the setting, the number of stages, the time, that stages unlock one at a time. For codebase: a short tour of the project. Don't reveal later stages.
- based_on: one or two sentences, shown to the candidate, on what real reported interviews this is modeled on (or "general practice problem" if no research).
"""

FILE_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
    "required": ["path", "content"],
}

STAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "kind": {"type": "string", "enum": ["implement", "bug", "feature", "analysis", "algorithm", "discussion"]},
        "evaluates": {"type": "array", "items": {"type": "string"}},
        "spec_level": {"type": "string", "enum": ["exact", "product", "symptom", "open"]},
        "completion": {"type": "string", "enum": ["tests", "interviewer"]},
        "done_when": {"type": "string"},
        "candidate_writes_tests": {"type": "boolean"},
        "work_estimate": {"type": "string"},
        "prompt_markdown": {"type": "string"},
        "time_budget_minutes": {"type": "number"},
        "starter_code": {"type": "string"},
        "reference_solution": {"type": "string"},
        "reference_files": {"type": "array", "items": FILE_SCHEMA},
        "tests": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "code": {"type": "string"},
                    "visible": {"type": "boolean"},
                },
                "required": ["name", "code", "visible"],
            },
        },
        "clarifications": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"topic": {"type": "string"}, "answer": {"type": "string"}},
                "required": ["topic", "answer"],
            },
        },
        "hints": {"type": "array", "items": {"type": "string"}},
        "follow_up_questions": {"type": "array", "items": {"type": "string"}},
        "rubric": {
            "type": "object",
            "properties": {
                "exceeds": {"type": "string"},
                "meets": {"type": "string"},
                "below": {"type": "string"},
            },
            "required": ["exceeds", "meets", "below"],
        },
        "common_pitfalls": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "title", "kind", "evaluates", "spec_level", "completion", "done_when", "candidate_writes_tests", "work_estimate",
        "prompt_markdown", "time_budget_minutes", "starter_code", "reference_solution",
        "reference_files", "tests", "clarifications", "hints", "follow_up_questions", "rubric", "common_pitfalls",
    ],
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "format": {"type": "string", "enum": ["coding", "codebase", "notebook"]},
        "ai_assist": {"type": "boolean"},
        "role_context": {"type": "string"},
        "interviewer_name": {"type": "string"},
        "overview": {"type": "string"},
        "based_on": {"type": "string"},
        "hire_bar": {"type": "string"},
        "setup_code": {"type": "string"},
        "files": {"type": "array", "items": FILE_SCHEMA},
        "stages": {"type": "array", "items": STAGE_SCHEMA, "minItems": 1, "maxItems": 5},
    },
    "required": [
        "title", "format", "role_context", "interviewer_name", "overview", "based_on", "hire_bar",
        "setup_code", "files", "stages",
    ],
}


def request_text(config: dict, brief: str | None, materials: str) -> str:
    fmt = config.get("format", "auto")
    lines = [f"Candidate's request: {config['prompt']}"]
    if config.get("company"):
        lines.append(f"Company: {config['company']}")
    if config.get("role"):
        lines.append(f"Role / level: {config['role']}")
    lines.append(f"Interview duration: {config['duration']} minutes.")
    if fmt == "ai":
        lines.append('Format must be "codebase" with ai_assist true: an AI-ASSISTED ROUND (see its rules).')
    elif fmt in ("coding", "codebase", "notebook"):
        lines.append(f'Format must be "{fmt}". ai_assist false.')
    elif systems_on(config):
        lines.append('Format must be "codebase". ai_assist false.')
    else:
        lines.append("Pick the format that fits the request and the research. Set ai_assist true only if the round lets the candidate use an AI assistant.")
    if systems_on(config):
        lines += ["", SYSTEMS_TEXT]
    try:
        past = variants.past_problems_text(skip_family=config.get("family") if config.get("variant") else None)
    except Exception as e:  # history is optional
        log.warning("past problems: %s", e)
        past = ""
    if past:
        lines += ["", past[:12000]]
    if materials:
        lines += ["", materials]
    if brief:
        lines += ["", brief]
    if config.get("regen"):
        lines += ["", regen_text(config["regen"], keep=bool(config.get("keep_project")))]
    if config.get("keep_project"):
        lines += ["", keep_project_text(config["keep_project"])]
    return "\n".join(lines)


def regen_text(rejected: list[dict], keep: bool = False) -> str:
    """Drafts the candidate saw and turned down before starting, with their comments."""
    if keep:
        head = ("THE CANDIDATE SAW AND REJECTED THESE DRAFTS FOR THIS REQUEST, but asked to keep the same project (see KEEP THE PROJECT). "
                "Write new tickets that don't repeat them: different bug mechanics and feature shapes, and a different interviewer name. "
                "The candidate's comments outrank your other choices, except the format, the length and keeping the project.")
    else:
        head = ("THE CANDIDATE SAW AND REJECTED THESE DRAFTS FOR THIS REQUEST. Write a new problem that doesn't repeat them: "
                "a different domain and data model, different bug mechanics and feature shapes, different names (including the interviewer's). "
                "The candidate's comments outrank your other choices, except the format and the length.")
    out = [head]
    for i, r in enumerate(rejected, 1):
        out.append(f"--- Rejected draft {i}: {r['title']}")
        out.append(r.get("overview", "")[:800])
        for st in r["stages"]:
            out.append(f"  * {st['title']}: {st['prompt'][:400]}")
        if r.get("identifiers"):
            out.append("  Names it used (don't reuse): " + ", ".join(r["identifiers"][:60]))
        out.append(f"  CANDIDATE'S COMMENT: {r['notes']}" if r.get("notes") else "  (no comment given)")
    return "\n".join(out)


def keep_project_info(plan: dict) -> dict:
    """What a regenerate needs to reuse a codebase problem's project: its files, and what each old stage changed,
    so the writer can take the old planted bugs out before planting new ones."""
    cur = {f["path"]: f["content"] for f in plan["files"]}
    changes = []
    for st in plan["stages"]:
        new = {**cur, **{f["path"]: f["content"] for f in st.get("reference_files") or []}}
        diff = "\n".join(
            "\n".join(difflib.unified_diff(cur.get(p, "").splitlines(), new[p].splitlines(), f"a/{p}", f"b/{p}", lineterm="", n=2))
            for p in sorted(new) if new[p] != cur.get(p))
        changes.append({"title": st["title"], "kind": st.get("kind", ""), "diff": diff[:6000]})
        cur = new
    return {"title": plan["title"], "files": plan["files"], "changes": changes}


def keep_project_text(kp: dict) -> str:
    L = ["KEEP THE PROJECT. The candidate liked the starting project of the rejected draft and wants new tickets on it. "
         "Same domain, package layout, file names and README. Rules:",
         "- Remove the rejected draft's planted bugs: apply the fixes from its bug stages below, so they are no longer in the starting files. "
         "Its feature stages were never built; leave those features out unless your new tickets want them.",
         "- Plant your new bugs and make any small changes your new tickets need (e.g. a hook a feature builds on).",
         "- files: return ONLY the starting files you change, each with its FULL new content. Every file you don't return stays exactly as below. "
         "Don't rename or delete files. Update README.md only if something it says is no longer true.",
         "- Tests and reference_files work as usual, on top of the project after your changes.",
         "",
         "THE PROJECT (as the rejected draft started it):"]
    for f in kp["files"]:
        L.append(f"=== {f['path']} ===\n{f['content']}")
    L.append("")
    L.append("WHAT EACH STAGE OF THE REJECTED DRAFT CHANGED (its reference solution):")
    for c in kp["changes"]:
        L.append(f"--- [{c['kind']}] {c['title']}")
        L.append(c["diff"] or "(no file changes)")
    return "\n".join(L)


def merge_kept_files(plan: dict, base: list[dict] | None):
    """KEEP THE PROJECT: the writer returned only the files it changed; put them over the kept project."""
    if not base or plan.get("format") != "codebase":
        return
    files = {f["path"]: f for f in base}
    for f in plan.get("files") or []:
        files[f["path"]] = f
    plan["files"] = list(files.values())


# ---------------------------------------------------------------- concurrency and systems topics (codebase only, opt-in)

def systems_on(config: dict) -> bool:
    return bool(config.get("systems")) and config.get("format", "auto") in ("auto", "codebase")


SYSTEMS_SKILLS = [
    "concurrency: running work in parallel under a cap (threads, concurrent.futures, asyncio)",
    "shared state and races (locks, queues, check-then-act)",
    "processes and failure handling (subprocess, exit codes, timeouts, retries with backoff)",
    "graph algorithms in real code (dependency order, cycle detection, skipping everything downstream)",
]

SYSTEMS_DOMAINS = [
    "CI pipeline task runner", "web crawler with a fetch limit", "background job queue with workers", "download manager",
    "build system with cached steps", "rate-limited API client", "cron-style scheduler", "log shipper that batches and retries",
    "batch image or file processor", "data sync worker between two stores", "package installer resolving dependencies",
    "webhook delivery service with retries", "health checker polling many services", "workflow engine with task dependencies",
]

SYSTEMS_TEXT = """CONCURRENCY AND SYSTEMS TOPICS (the candidate turned these on). The project is a program that does real work at the same time, not only pure logic. Build the stages around these, mixing in algorithms where it fits:
- Concurrency: threads, concurrent.futures (ThreadPoolExecutor, wait with FIRST_COMPLETED, as_completed), asyncio (gather, Semaphore, create_subprocess_exec), queue.Queue, Lock, Event, Semaphore. Running work in parallel up to a cap; reacting to whichever task finishes first.
- Processes and failure: subprocess (run small commands: use [sys.executable, "-c", ...] so it works anywhere), exit codes, timeouts, cancellation, retries with exponential backoff.
- Algorithms inside it: a dependency graph (ready set, topological order, cycle detection before running, skipping everything downstream of a failure), priority scheduling with a heap, critical path. A good stage combines both, e.g. a scheduler whose ordering is a graph problem and whose running is a concurrency problem.
- Bugs worth planting: a shared counter or dict updated without a lock; check-then-act between threads; waiting for ALL futures where it should react to the first, so work runs one batch at a time; a semaphore or lock not released when a task raises; an exception inside a future that nobody calls result() on, so a failure is silently lost; a blocking call (time.sleep, subprocess.run) inside async code that stalls everything; backoff that doesn't grow or retries one time too many; marking only direct children as skipped instead of everything downstream.
- Good design lets tests be fast and reliable: pass in the sleep or clock function (e.g. sleep=time.sleep as a parameter), keep the scheduling decisions in plain functions and the running in a thin layer. The interviewer can ask about that split.

TESTS FOR CONCURRENT CODE (this overrides "no wall-clock time" for these stages, under these rules):
- Every test must give the same result every run. A test that passes only most of the time is a broken test.
- Prove things ran at the same time with structure, not luck: tasks that wait on a threading.Barrier or Event (they can only all finish if they ran together), or record start/end times and check that intervals overlap. When you check total time, use wide margins: e.g. 4 tasks of 0.3 s with a cap of 2 must take between 0.5 s and 1.1 s.
- Prove the cap holds by tracking the current and maximum number of running tasks inside the task, under a lock.
- For a race bug, make the reference test reproduce it every time: give the code a hook that widens the window (a tiny sleep between read and write passed in as a parameter, or a Barrier), never rely on the scheduler happening to interleave.
- Never let a test hang: use timeouts (future.result(timeout=5), thread.join(timeout=5), asyncio.wait_for) and daemon threads. Each test finishes in under 3 seconds; use sleeps of 0.05-0.3 s.
- Commands in tests use sys.executable -c "...", never shell tools that may be missing."""


# ---------------------------------------------------------------- blueprint: decide what to test before writing

# Domains to suggest. The server picks a few at random so the writer doesn't fall back on the same one every time.
DOMAINS = [
    "restaurant table reservations", "warehouse pick lists", "clinic appointment reminders", "ride-share driver payouts",
    "library holds and waitlists", "conference talk scheduling", "gym class bookings", "package tracking events",
    "employee shift swaps", "expense report approvals", "podcast episode feeds", "flight seat maps",
    "school grade books", "event ticket resale", "home energy meter readings", "pet adoption applications",
    "recipe scaling and shopping lists", "hotel housekeeping assignments", "invoice dunning (late payment reminders)",
    "bike-share dock balancing", "customer support ticket routing", "feature flag rollouts", "photo album sharing",
    "subscription plan changes and proration", "IoT sensor alerts", "parking permits", "job application pipeline",
    "inventory reorder points", "online course progress", "coupon and promo rules", "chat message read receipts",
    "build pipeline caching", "log ingestion and retention", "A/B experiment assignment", "food delivery dispatch",
    "museum ticket time slots", "volunteer sign-ups", "insurance claim intake", "car rental fleet availability",
    "sports league standings", "translation memory for a localization team", "on-call rotation schedules",
]

# What problem writers reach for by default. Avoided unless the request asks for it.
OVERUSED = [
    "Q&A forum / question-answer board", "upvotes and downvotes", "cursor pagination", "search tokenizer / stop words",
    "rate limiter", "LRU cache", "bank account transfers", "to-do list", "URL shortener", "parking lot",
    "notification digests", "library book checkout",
]

SKILLS = [
    "debugging from a vague symptom", "finding your way in unfamiliar code", "deciding under unclear requirements (asking good questions)",
    "designing a small API", "knowing what to test (writing their own tests)", "reading code and explaining it",
    "talking through trade-offs", "building exactly what a clear spec says", "extending existing code without breaking it",
    "algorithmic thinking and complexity", "data cleaning and careful metric definitions",
]

BLUEPRINT_SYSTEM = """You plan a practice technical interview BEFORE anyone writes it. You decide what each stage evaluates and what kind of ticket tests it. Someone else writes the code and tests from your blueprint.

Work in this order:
1. What a real interviewer at this company and round is trying to learn. Use the research and the candidate's request: reported question styles, what the round claims to test, how detailed real tickets were. Pick 2-4 skills that matter most for this round.
2. Stages: for each one decide what it evaluates (1-2 skills), then the ticket kind and how much the ticket spells out:
   - spec_level "exact": full API and acceptance criteria. Tests following a clear spec.
   - "product": what users want in plain words; the candidate chooses the design; edge-case rules are not in the ticket and the interviewer answers them when asked. Tests judgment and asking questions.
   - "symptom": a user complaint or bug report, no repro code or file names. Tests debugging from symptoms.
   - "open": a judgment question with little code (how would you make it faster / safer / easier to extend, review this function, what breaks if X). Short, 5-10 minutes. Tests reasoning and communication.
   Real rounds mix these. Unless the research says this company's tickets are always precise (e.g. CodeSignal-style levels), use at least two different spec levels, and with 3+ stages at most one "exact" stage. A notebook stage is "exact" (a precisely defined metric) or "product" (a business question whose metric definition the candidate must pin down by asking).
3. completion: "tests" when passing automatic tests proves it is done; "interviewer" when part of it can't be auto-tested (they write their own tests, make a design choice, answer an open question). Notebook stages always use "interviewer". Open stages always use "interviewer".
4. candidate_writes_tests: true for at most one stage, and only when the round plausibly asks for it (practical/codebase rounds often do; algorithm screens rarely).
5. The domain: realistic for the company's product area or the round's description, but not the obvious first idea. Prefer one of the suggested domains unless the request, research or the variant brief points elsewhere. Avoid the overused list. Do not reuse the domain of a recently generated problem.

TIME. minutes is the stage's budget; all budgets add up to about 85% of the length. A strong candidate must finish each stage's work in about 70% of its budget, follow-up questions included. Real times for a strong candidate talking out loud:
- reading and clarifying a ticket 2-3 min; each follow-up question answered 2-3 min
- codebase (a 1000-1500 line project, skimmed, not read in full): getting oriented 6-10 min (in the first stage); one bug in code they haven't read, from reproducing and finding it to fixed 12-18 min; a feature touching 2-3 files 18-28 min; writing their own tests 5-8 min
- coding: a simple method 3-5 min; a method with real logic 8-12 min; each extra edge-case rule +2-3 min
- notebook: one question needing a merge or groupby and a careful look at the data 8-12 min
- an open discussion stage 5-10 min
- AI-assisted round (the candidate uses an AI chat assistant): reading and planning a part 3-5 min; each prompt plus reviewing and applying its change 3-5 min; tracing a failing test to its cause 5-8 min. Its parts build one feature from a spec, and the skills are: understanding the spec, planning before prompting, catching underspecified details, verifying the AI's work, staying in control of the AI.
The number of stages is not fixed. Choose it from the content and the length: add up the real times for the work you want to include and fit that into the length. A 45-minute round may be a single bug that takes real digging plus a short discussion; a 2-hour round may have 4-5 stages; a format with fixed levels (e.g. CodeSignal-style) keeps its levels. Fewer, well-sized stages beat many rushed ones. For example, a first-stage bug in a new 1000-1500 line codebase needs about 30-35 minutes of budget, because getting oriented is part of it: a 45-minute codebase round is usually that one bug plus a short second stage (a small change or an open discussion), and a 60-minute round fits a bug and a small feature. In each stage's idea, keep the scope to one main thing: one bug (not two), or one feature with at most two edge-case rules."""

BLUEPRINT_SCHEMA = {
    "type": "object",
    "properties": {
        "round_evaluates": {"type": "array", "items": {"type": "string"}},
        "domain": {"type": "string"},
        "why_domain": {"type": "string"},
        "stages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idea": {"type": "string"},
                    "kind": {"type": "string"},
                    "evaluates": {"type": "array", "items": {"type": "string"}},
                    "spec_level": {"type": "string", "enum": ["exact", "product", "symptom", "open"]},
                    "completion": {"type": "string", "enum": ["tests", "interviewer"]},
                    "candidate_writes_tests": {"type": "boolean"},
                    "done_when": {"type": "string"},
                    "minutes": {"type": "number"},
                },
                "required": ["idea", "kind", "evaluates", "spec_level", "completion", "candidate_writes_tests", "done_when", "minutes"],
            },
        },
    },
    "required": ["round_evaluates", "domain", "why_domain", "stages"],
}


def recent_titles(sessions_dir: Path, limit: int = 12) -> list[str]:
    """Titles of the most recently generated problems (any session on disk, saved or not)."""
    out: list[str] = []
    for f in sorted(sessions_dir.glob("*/session.json"), reverse=True):
        try:
            d = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if (d.get("config") or {}).get("plan_file"):
            continue  # a replay, not a new problem
        t = (d.get("plan") or {}).get("title")
        if t and t not in out:
            out.append(t)
        if len(out) >= limit:
            break
    return out


async def make_blueprint(config: dict, request: str, cwd: str, vbrief: dict | None = None, tools=None) -> dict | None:
    import random
    systems = systems_on(config)
    suggested = random.sample(SYSTEMS_DOMAINS if systems else DOMAINS, 5)
    L = [request, "", "SKILLS TO CHOOSE FROM (or name another): " + "; ".join(SKILLS + (SYSTEMS_SKILLS if systems else [])),
         "SUGGESTED DOMAINS (picked at random): " + "; ".join(suggested),
         "OVERUSED (avoid unless the request asks for it): " + "; ".join(OVERUSED)]
    recent = recent_titles(Path(cwd).parent)
    if config.get("keep_project"):
        L.append(f"KEEP THE PROJECT: the domain is fixed by the existing project ({config['keep_project']['title']}). Plan new stages on it.")
        recent = []
    if recent:
        L.append("RECENTLY GENERATED PROBLEMS (use a different domain): " + "; ".join(recent))
    if vbrief:
        L.append("VARIANT BRIEF (keep its domain and stage ideas; add the rest): " + json.dumps(
            {k: vbrief.get(k) for k in ("domain", "stages", "must_avoid", "difficulty")})[:4000])
    try:
        bp = await llm.ask_json(BLUEPRINT_SYSTEM, "\n".join(L), BLUEPRINT_SCHEMA, model=llm.PLAN_MODEL, effort="medium", timeout=300, cwd=cwd, tools=tools)
    except Exception as e:
        log.warning("blueprint failed: %s", e)
        return None
    bp["suggested_domains"] = suggested
    return bp


def blueprint_text(bp: dict) -> str:
    L = ["BLUEPRINT (decided before writing; follow it, and use each stage's minutes as its time_budget_minutes):",
         f"This round evaluates: {', '.join(bp['round_evaluates'])}",
         f"Domain: {bp['domain']} ({bp['why_domain']})"]
    for i, st in enumerate(bp["stages"], 1):
        L.append(f"Stage {i} ({st['minutes']:g} min, {st['kind']}): {st['idea']}")
        L.append(f"  evaluates: {', '.join(st['evaluates'])}; spec_level: {st['spec_level']}; completion: {st['completion']}; "
                 f"candidate_writes_tests: {str(st['candidate_writes_tests']).lower()}; done_when: {st['done_when']}")
    return "\n".join(L)


# ---------------------------------------------------------------- verification

def _stage_tests(stage: dict, j: int) -> list[dict]:
    return [{"name": f"{j}::{t['name']}", "code": t["code"]} for t in stage["tests"]]


def _collect_failures(res: dict, bad: set, problems: list, label: str):
    if res["load_error"]:
        problems.append(f"{label}: code fails to load: {res['load_error'][-600:]}")
        return
    for r in res["results"]:
        if r["status"] != "passed":
            j, name = r["name"].split("::", 1)
            bad.add((int(j), name))
            problems.append(f"Stage {int(j) + 1} test '{name}' fails against {label}: {r['status']}: {r['error']} (line: {r['line']})")


async def _verify_coding(plan: dict, workdir: Path) -> list[str]:
    problems: list[str] = []
    stages = plan["stages"]
    bad: set = set()
    for k, stage in enumerate(stages):
        if not (stage.get("reference_solution") or "").strip() and k:
            stage["reference_solution"] = stages[k - 1]["reference_solution"]  # an open stage changes no code
        tests = [t for j in range(k + 1) for t in _stage_tests(stages[j], j)]
        res = await runner.run_tests(workdir, stage["reference_solution"], tests)
        _collect_failures(res, bad, problems, f"stage {k + 1} reference_solution")
    for j, stage in enumerate(stages):
        stage["tests"] = [t for t in stage["tests"] if (j, t["name"]) not in bad]
    return problems


def files_dict(files: list[dict]) -> dict[str, str]:
    return {f["path"].lstrip("/"): f["content"] for f in files}


def test_timeout(plan: dict) -> float:
    """Seconds per test. Concurrent code gets more room (sleeps, threads starting up, subprocesses)."""
    return 8.0 if plan.get("systems") else 3.0


async def _verify_codebase(plan: dict, workdir: Path) -> list[str]:
    problems: list[str] = []
    stages = plan["stages"]
    vdir = workdir / ".verify"
    vdir.mkdir(parents=True, exist_ok=True)
    state = files_dict(plan["files"])
    if not state:
        return ["files is empty: a codebase plan needs the starting project"]
    bad: set = set()
    trivial: list[int] = []
    # Concurrent code: run everything 3 times, so a test that only passes sometimes is caught here, not in the interview.
    runs = 3 if plan.get("systems") else 1
    tt = test_timeout(plan)
    for k, stage in enumerate(stages):
        # Before this stage's fix, at least one of its tests must fail (every time, for concurrent code).
        for _ in range(runs if stage["tests"] else 0):
            before = await runner.run_tests(vdir, None, _stage_tests(stage, k), test_timeout=tt, files=state)
            if not before["load_error"] and before["results"] and all(r["status"] == "passed" for r in before["results"]):
                trivial.append(k)
                problems.append(f"Stage {k + 1} tests all pass on the code before the stage's change"
                                + (" in at least one of 3 runs, so they don't reliably reproduce the bug." if runs > 1 else ", so they don't reproduce the bug / require the feature."))
                break
        state = {**state, **files_dict(stage["reference_files"])}
        tests = [t for j in range(k + 1) for t in _stage_tests(stages[j], j)]
        for i in range(runs):
            res = await runner.run_tests(vdir, None, tests, test_timeout=tt, files=state)
            _collect_failures(res, bad, problems, f"the project after stage {k + 1}'s reference_files" + (f" (run {i + 1} of {runs})" if runs > 1 else ""))
    for j, stage in enumerate(stages):
        stage["tests"] = [t for t in stage["tests"] if (j, t["name"]) not in bad]
    plan["_trivial_stages"] = trivial
    return problems


async def _verify_notebook(plan: dict, workdir: Path) -> list[str]:
    problems: list[str] = []
    base = files_dict(plan["files"])
    workspace.write_files(workdir, base)
    if (plan.get("setup_code") or "").strip():
        res = await runner.run_script(workdir, plan["setup_code"], timeout=60, filename="_setup_data.py")
        (workdir / "_setup_data.py").unlink(missing_ok=True)
        if not res["ok"]:
            return [f"setup_code failed: {(res['stderr'] or res['stdout'])[-800:]}"]
    state = dict(base)
    for k, stage in enumerate(plan["stages"]):
        stage["ground_truth"] = None
        changed = files_dict(stage.get("reference_files", []))
        if changed:
            state.update(changed)
            workspace.write_files(workdir, changed)
        ref = stage.get("reference_solution") or ""
        if not ref.strip():
            continue
        code = ref + "\n\nprint('@@ANSWER@@' + repr(ANSWER)[:4000])\n"
        r = await runner.run_script(workdir, code, timeout=60, filename="_reference.py", isolated=False)
        (workdir / "_reference.py").unlink(missing_ok=True)
        marker = "@@ANSWER@@"
        if r["ok"] and marker in r["stdout"]:
            stage["ground_truth"] = r["stdout"].split(marker, 1)[1].strip()
        else:
            problems.append(f"Stage {k + 1} reference_solution failed: {(r['stderr'] or r['stdout'])[-800:]}")
    # Put the helper files back to how the candidate starts.
    workspace.write_files(workdir, base)
    for p in set(state) - set(base):
        (workdir / p).unlink(missing_ok=True)
    return problems


async def verify(plan: dict, workdir: Path) -> list[str]:
    plan.setdefault("files", [])
    for s in plan["stages"]:
        s.setdefault("reference_files", [])
        s.setdefault("kind", "implement")
        s.setdefault("spec_level", "exact")
        s.setdefault("completion", "tests")
        if s["spec_level"] == "open" or plan["format"] == "notebook":
            s["completion"] = "interviewer"
        if s["spec_level"] == "open":
            s["tests"] = []
    if plan["format"] == "notebook":
        for s in plan["stages"]:
            s["tests"] = []
        return await _verify_notebook(plan, workdir)
    if plan["format"] == "codebase":
        return await _verify_codebase(plan, workdir)
    return await _verify_coding(plan, workdir)


def serious(plan: dict, problems: list[str]) -> bool:
    """Worth a second (slow) generation call? Otherwise just drop the failing tests."""
    if not problems:
        return False
    if any("fails to load" in p or "setup_code failed" in p or "reference_solution failed" in p or "files is empty" in p for p in problems):
        return True
    if plan.get("_trivial_stages"):
        return True
    if plan["format"] != "notebook" and any(len(s["tests"]) < 2 for s in plan["stages"] if s.get("spec_level") != "open"):
        return True
    return False


def finalize(plan: dict):
    """Removes stages that can't work so the candidate never sees a broken one."""
    if plan["format"] == "notebook":
        return
    keep = []
    for i, s in enumerate(plan["stages"]):
        if s.get("spec_level") == "open":
            keep.append(s)  # a discussion stage: no tests on purpose, the interviewer judges it
            continue
        if not s["tests"] or i in plan.get("_trivial_stages", []):
            log.warning("dropping unusable stage %d: %s", i + 1, s["title"])
            continue
        keep.append(s)
    if keep and len(keep) < len(plan["stages"]):
        if plan["format"] == "codebase":
            # Later stages' reference_files build on dropped ones; fold them forward.
            acc: dict[str, str] = {}
            new = []
            for s in plan["stages"]:
                acc.update(files_dict(s["reference_files"]))
                if s in keep:
                    s["reference_files"] = [{"path": p, "content": c} for p, c in acc.items()]
                    acc = {}
                    new.append(s)
            keep = new
        plan["stages"] = keep


# ---------------------------------------------------------------- main entry

async def make_plan(config: dict, workdir: Path, cwd: str, progress, materials: str = "") -> dict:
    brief = None
    research_result = None
    if config.get("prior_research"):
        # A new variant of an earlier problem: the research is already done.
        research_result = config["prior_research"]
        brief = research.brief(research_result)
        await progress("Reusing the research from the earlier problem...")
    elif config.get("research", True):
        who = " ".join(x for x in [config.get("company"), config.get("role")] if x) or "this kind of interview"
        await progress(f"Researching real interview reports for {who}...")
        research_result = await research.research(config, cwd, materials)
        if research_result:
            brief = research.brief(research_result)
            n = len(research_result["reported_questions"])
            await progress(f"Found {n} reported question{'s' if n != 1 else ''}. Writing the problem and tests...")
        else:
            await progress("Research didn't come back; writing the problem from general knowledge...")
    else:
        await progress("Writing the problem and tests...")

    tools = ["Read", "Glob", "Grep"] if materials else None
    prompt = request_text(config, brief, materials)

    variant = config.get("variant")
    vbrief = None
    if variant and not config.get("keep_project"):  # a kept project already fixes the domain
        n = len(variant["priors"])
        tried = sum(len(p["attempts"]) for p in variant["priors"])
        await progress(f"Reviewing your {n} earlier problem{'s' if n != 1 else ''} from this request"
                       + (f" and {tried} attempt report{'s' if tried != 1 else ''}" if tried else "")
                       + " to plan something different...")
        vbrief = await variants.make_brief(config, variant, research_result, cwd)
        if vbrief:
            await progress(f"New problem: {vbrief['domain'][:140]}. Writing it...")
        prompt += "\n\n" + variants.brief_for_writer(vbrief, variant)

    # Decide what each stage tests and how much its ticket says, before writing anything.
    await progress("Deciding what each stage should test...")
    bp = await make_blueprint(config, prompt, cwd, vbrief, tools)
    if bp:
        log.info("blueprint: %s", json.dumps(bp)[:3000])
        await progress("Plan: " + "; ".join(f"{st['spec_level']} {st['kind']}" for st in bp["stages"])
                       + f" in {bp['domain'][:80]}. Writing the problem and tests...")
        prompt += "\n\n" + blueprint_text(bp)

    # Files already in the folder (uploaded data) survive a rewrite; anything a plan generated doesn't.
    keep = {f for f in workdir.rglob("*") if f.is_file()}
    kept = (config.get("keep_project") or {}).get("files")  # regenerate that keeps the codebase
    flags = {"systems": True} if systems_on(config) else {}
    plan, problems = await _write_and_verify(prompt, workdir, cwd, tools, progress, kept, flags)

    # Is it really doable in the time? Writers underestimate, so a second pass estimates honestly
    # and, if a stage is too big, the plan is written again with cuts.
    duration = int(config.get("duration") or 60)
    await progress(f"Checking it fits in {duration} minutes and reads like real tickets...")
    size = await check_size(plan, duration, cwd)
    log.info("size check: %s", size)
    if size["oversized"] or size.get("unrealistic"):
        worst = max(size["stages"], key=lambda r: r["minutes"] / r["budget"] if r["budget"] else 0)
        if size["oversized"]:
            await progress(f"Too much work (\"{worst['title']}\" needs about {worst['minutes']:.0f} of its {worst['budget']:g} min). Cutting it down...")
        else:
            await progress("Some tickets give away too much for how vague they should be. Rewriting them...")
        first, first_problems, first_size = plan, problems, size
        flagged = review_notes(size)
        await progress(f"Revising stage{'s' if len(flagged) != 1 else ''} {', '.join(map(str, flagged))} only...")
        revised = await _revise(prompt, plan, size, workdir, cwd, tools, progress)
        prompt += shrink_text(plan, size)  # kept for any later rewrite, so it stays small
        if revised:
            plan, problems = revised
        else:
            await progress("The quick revision didn't work; rewriting the whole problem...")
            for f in workdir.rglob("*"):
                if f.is_file() and f not in keep:
                    f.unlink()
            plan, problems = await _write_and_verify(prompt, workdir, cwd, tools, progress, kept, flags)
        size = await check_size(plan, duration, cwd)
        log.info("size re-check: %s", size)
        def badness(z):  # how far over time the worst stage is, plus a penalty per ticket that gives too much away
            return max(z["load"], 0.8) + 0.3 * sum(1 for r in z["stages"] if r.get("realism"))
        if size.get("stages") and badness(size) > badness(first_size) and first["format"] != "notebook":
            plan, problems, size = first, first_problems, first_size  # the rewrite came out worse; keep the first
        # One more quick pass on whatever is still flagged; it's about a minute, much cheaper than a rewrite.
        if size.get("stages") and (size["oversized"] or size.get("unrealistic")) and plan["format"] != "notebook":
            flagged = review_notes(size)
            await progress(f"Still a bit long; tightening stage{'s' if len(flagged) != 1 else ''} {', '.join(map(str, flagged))}...")
            again = await _revise(prompt, plan, size, workdir, cwd, tools, progress)
            if again:
                size2 = await check_size(again[0], duration, cwd)
                log.info("size check after second revision: %s", size2)
                if size2.get("stages") and badness(size2) < badness(size):
                    plan, problems = again
                    size = size2
        size["rewritten"] = True

    if variant:
        await progress("Checking it doesn't repeat your earlier problems...")
        verdict = await variants.check(plan, variant, vbrief, cwd)
        log.info("variant check: %s", verdict)
        if verdict["too_similar"]:
            await progress("Too close to an earlier problem (" + "; ".join(verdict["overlaps"])[:160] + "). Rewriting it...")
            for f in workdir.rglob("*"):
                if f.is_file() and f not in keep:
                    f.unlink()
            first, first_problems = plan, problems
            plan, problems = await _write_and_verify(prompt + variants.rewrite_text(plan, verdict), workdir, cwd, tools, progress, kept, flags)
            verdict2 = await variants.check(plan, variant, vbrief, cwd)
            log.info("variant re-check: %s", verdict2)
            if len(verdict2["overlaps"]) > len(verdict["overlaps"]) and first["format"] != "notebook":
                # The rewrite came out worse; keep the first draft (its files live in the plan, so nothing to redo).
                plan, problems = first, first_problems
            else:
                verdict = {**verdict2, "rewritten": True}
        plan["variant"] = {
            "brief": vbrief, "check": verdict, "options": variant.get("options") or {},
            "of": [p["title"] for p in variant["priors"]],
        }

    if config.get("format") == "ai":
        plan["ai_assist"] = True
    plan["ai_assist"] = bool(plan.get("ai_assist")) and plan["format"] == "codebase"
    plan["systems"] = bool(plan.get("systems")) and plan["format"] == "codebase"
    plan["size_check"] = size
    if bp:
        plan["blueprint"] = bp
    plan["verification_problems"] = problems
    if research_result:
        plan["research"] = research_result
    return plan


SIZE_SYSTEM = """You estimate how long a practice interview problem really takes. Picture a strong candidate (would pass at a good company) in a live interview: they read the prompt, ask one or two questions, explain their plan out loud, write the code, run tests, and fix one or two small mistakes. In a codebase round they first have to find their way around code they have never seen.

For each stage, list the work items with realistic minutes for that person and add them up. Use these as anchors:
- reading and clarifying a stage prompt: 2-3 min
- coding: a simple method 3-5 min; each extra rule or edge case +2-3 min; a method with real logic (sorting with tie-breaks, windows, nested data) 8-12 min; one failing test and fix 3-5 min
- codebase: getting oriented in a new project 6-10 min for about 1000-1500 lines (first stage; they skim, they don't read every file; more for a bigger project); one bug in unread code from reproducing and finding it to fixed 12-18 min; a feature touching 2-3 files plus tests 18-28 min
- notebook: one question needing a merge or groupby and a careful look at the data 8-12 min
- writing their own test cases, when a stage asks for them: 5-8 min
- follow-up questions after the stage is solved, answered out loud: 2-3 min each; they come out of the same stage budget, so include them
"Lines the candidate must write or change" is measured from the reference solution: a real person writes about 2-4 lines a minute including thinking, less for tricky logic.
Be honest, not optimistic. Then for every stage whose estimate is above the target, say concretely what to cut to bring it to the target: a whole requirement, method, edge case, a second follow-up question, or a test the candidate must write. Keep at least one follow-up question per stage; the interviewer already shortens follow-ups when time runs short. In a codebase round the starting project's size is chosen on purpose (big enough that the candidate has to search, not read everything): never suggest shrinking the project; cut what the tickets ask instead. Never suggest making it faster by telling the candidate more (naming the file or function where the bug is, giving signatures or helper functions to use, adding repro code). That makes the interview less real.

Also check each ticket reads like a real one at its spec_level. Write a problem in "realism" only when it gives away part of what the stage is meant to test; otherwise write "" (minor wording, bold text or style is fine; don't write "mostly fine"). Naming the one entry point or setting the tests call is fine at any level:
- "exact": fine to give the full API.
- "product": should describe what users want in plain words. Problems: it lists the internal functions to write, names helper functions to call, says which files to change, or spells out every edge-case rule.
- "symptom": should read like a user's complaint. Problems: it includes repro code, file names, function names a user wouldn't know, or the cause.
- "open": should be a question with little code. Problem: it's really a full coding task.
Any level: a numbered to-do list of implementation steps is a problem."""

SIZE_SCHEMA = {
    "type": "object",
    "properties": {
        "stages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "items": {"type": "string"},
                    "minutes": {"type": "number"},
                    "cut": {"type": "string"},
                    "realism": {"type": "string"},
                },
                "required": ["items", "minutes", "cut", "realism"],
            },
        },
    },
    "required": ["stages"],
}


def _changed_lines(old: str, new: str) -> int:
    return sum(1 for l in difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), lineterm="", n=0)
               if l[:1] in "+-" and not l.startswith(("+++", "---")) and l[1:].strip())


def size_text(plan: dict, duration: int) -> str:
    L = [f"Interview length: {duration} min. Format: {plan.get('format')}. Title: {plan.get('title')}"]
    if plan.get("ai_assist"):
        L.append("AI-ASSISTED ROUND: the candidate has an AI chat assistant that writes code they review and apply, so typing time is small. "
                 "Count instead: reading and planning each part 3-5 min, each prompt plus reviewing its change 3-5 min, running tests and tracing a "
                 "failure 5-8 min, asking about underspecified details 1-2 min each. Lines to write matter much less here.")
    if plan.get("systems"):
        L.append("CONCURRENCY / SYSTEMS ROUND: this code is slower to write and debug than plain logic. Anchors: a worker pool or scheduler with a "
                 "concurrency cap 15-25 min; finding a race or a stuck thread from a symptom 12-20 min; adding retries with backoff or a timeout 8-12 min; "
                 "a graph step (dependency order, cycle check, skipping everything downstream) 6-10 min on top.")
    base = {f["path"]: f["content"] for f in plan.get("files") or []}
    if base:
        L.append(f"Project the candidate starts with: {len(base)} files, {sum(c.count(chr(10)) + 1 for c in base.values())} lines")
    prev_code = ""
    for j, st in enumerate(plan["stages"], 1):
        budget = float(st.get("time_budget_minutes") or 0)
        L.append("")
        L.append(f"STAGE {j} [{st.get('kind')}] {st['title']}: budget {budget:g} min, TARGET at most {0.7 * budget:.0f} min for a strong candidate")
        L.append(f"spec_level: {st.get('spec_level', 'exact')}; evaluates: {', '.join(st.get('evaluates') or [])}; "
                 f"candidate writes their own tests: {'yes' if st.get('candidate_writes_tests') else 'no'}")
        L.append(st["prompt_markdown"][:2500])
        tests = st.get("tests") or []
        L.append(f"Tests the system runs: {len(tests)} ({sum(1 for t in tests if t.get('visible'))} visible)")
        if st.get("follow_up_questions"):
            L.append(f"Follow-up questions asked after it's solved ({len(st['follow_up_questions'])}): " + " | ".join(q[:150] for q in st["follow_up_questions"]))
        if plan.get("format") == "coding" and st.get("reference_solution"):
            start = prev_code + ("\n" + st["starter_code"] if st.get("starter_code") else "") if prev_code else st.get("starter_code") or ""
            L.append(f"Lines the candidate must write or change: about {_changed_lines(start, st['reference_solution'])}")
            prev_code = st["reference_solution"]
        elif st.get("reference_files"):
            n = 0
            for f in st["reference_files"]:
                n += _changed_lines(base.get(f["path"], ""), f["content"])
                base[f["path"]] = f["content"]
            L.append(f"Lines the candidate must write or change: about {n}, in {len(st['reference_files'])} file(s): " + ", ".join(f["path"] for f in st["reference_files"]))
    return "\n".join(L)


async def check_size(plan: dict, duration: int, cwd: str) -> dict:
    """{oversized, stages: [{budget, minutes, cut}], text}. A stage is oversized when the estimate is
    over 80% of its budget (the target is 70%; the extra 10% allows for estimate noise)."""
    got = None
    for attempt in range(2):  # one retry: a timeout here would let an oversized problem through unchecked
        try:
            got = await llm.ask_json(SIZE_SYSTEM, size_text(plan, duration), SIZE_SCHEMA, model=llm.TURN_MODEL, effort="medium", timeout=420, cwd=cwd)
            break
        except Exception as e:
            log.warning("size check failed (attempt %d): %s", attempt + 1, e)
            err = str(e)
    if got is None:
        return {"oversized": False, "stages": [], "error": err}
    rows = []
    for st, est in zip(plan["stages"], got.get("stages") or []):
        budget = float(st.get("time_budget_minutes") or 0)
        rows.append({"title": st["title"], "budget": budget, "minutes": float(est.get("minutes") or 0),
                     "items": est.get("items", ""), "cut": est.get("cut", ""), "realism": (est.get("realism") or "").strip()})
    over = [r for r in rows if r["budget"] and r["minutes"] > 0.8 * r["budget"]]
    unreal = [r for r in rows if r["realism"]]
    return {"oversized": bool(over), "unrealistic": bool(unreal), "stages": rows,
            "load": max((r["minutes"] / r["budget"] for r in rows if r["budget"]), default=0)}


def shrink_text(plan: dict, size: dict) -> str:
    L = ["\n\nYOU ALREADY WROTE THIS PLAN, BUT A REVIEW FOUND PROBLEMS. A strong candidate would need:"]
    for j, r in enumerate(size["stages"], 1):
        flag = "  <-- TOO LONG" if r["budget"] and r["minutes"] > 0.8 * r["budget"] else ""
        L.append(f"- Stage {j} \"{r['title']}\": about {r['minutes']:.0f} min of work for a {r['budget']:g} min budget (target {0.7 * r['budget']:.0f}){flag}. Work: {r['items'][:400]}")
        if flag and r["cut"]:
            L.append(f"  Cut: {r['cut'][:400]}")
        if r.get("realism"):
            L.append(f"  Doesn't read like a real ticket at its spec_level: {r['realism'][:400]}")
    L.append("Write the full plan again with the same idea and blueprint. Cut whole requirements so every stage fits its target; "
             "if a stage can't fit even then, drop the least important stage (or fold a small one into another) and split its time among the rest, "
             "keeping each remaining stage's spec_level, completion and candidate_writes_tests. "
             "Never shrink a stage by telling the candidate more (file names, function names, helpers, repro code). "
             "Fix every ticket that doesn't read like a real one. "
             "Do not raise the budgets; their total stays about 85% of the interview length.")
    return "\n".join(L)


REVISE_SCHEMA = {
    "type": "object",
    "properties": {
        "stages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"number": {"type": "integer"}, "stage": STAGE_SCHEMA},
                "required": ["number", "stage"],
            },
        },
        "files": {"type": "array", "items": FILE_SCHEMA},
        "drop_stages": {"type": "array", "items": {"type": "integer"}},
        "budgets": {"type": "array", "items": {"type": "number"}},
        "setup_code": {"type": "string"},
    },
    "required": ["stages", "files", "drop_stages", "budgets", "setup_code"],
}


def review_notes(size: dict) -> list[int]:
    """1-based numbers of the stages the review flagged (too long, or giving too much away)."""
    return [j for j, r in enumerate(size["stages"], 1)
            if (r["budget"] and r["minutes"] > 0.8 * r["budget"]) or r.get("realism")]


async def _revise(prompt: str, plan: dict, size: dict, workdir: Path, cwd: str, tools, progress) -> tuple[dict, list[str]] | None:
    """Fix only the stages the review flagged, instead of writing the whole problem again.
    Returns (plan, problems), or None when the revision didn't work (then the caller rewrites everything)."""
    flagged = review_notes(size)
    if not flagged:
        return None
    shown = {k: v for k, v in plan.items() if k not in ("research", "verification_problems", "size_check", "blueprint") and not k.startswith("_")}
    ask = (
        prompt
        + "\n\nTHE PLAN YOU WROTE (already checked by running it):\n" + json.dumps(shown)
        + shrink_text(plan, size).replace("Write the full plan again with the same idea and blueprint.", "Revise only what's needed.")
        + "\n\nREVISE, DON'T REWRITE. Return only stage(s) " + ", ".join(map(str, flagged))
        + " with their full new content (number is 1-based, as in the plan). Leave every other stage exactly as it is. Rules:\n"
        "- Cut scope in the flagged stages: remove whole requirements, edge-case rules, a second bug, extra tests the candidate must write, or a second follow-up question (keep one per stage). Fix the wording problems the review found.\n"
        "- If a cut needs the starting project to change (e.g. removing a second planted bug), return those starting files in `files` with their full new content. Otherwise files: [].\n"
        "- If you change a file that a LATER stage's reference_files also contain, return that later stage too, with its reference_files updated to build on your change.\n"
        "- If a stage can't fit even after cuts, list it in drop_stages instead (and don't return it). Only do this when needed.\n"
        "- budgets: the time_budget_minutes of every stage that remains, in order, adding up to about 85% of the length. Return [] to keep the current budgets.\n"
        "- setup_code: \"\" to keep it.\n"
        "- Tests, reference work and stage fields follow the same rules as before."
    )
    try:
        got = await llm.ask_json(PLAN_SYSTEM, ask, REVISE_SCHEMA, model=llm.PLAN_MODEL, effort=llm.PLAN_EFFORT, timeout=llm.PLAN_TIMEOUT, cwd=cwd, tools=tools)
    except Exception as e:
        log.warning("targeted revision failed: %s", e)
        return None
    new = json.loads(json.dumps(plan))
    n = len(new["stages"])
    for item in got.get("stages") or []:
        k = int(item.get("number") or 0)
        if 1 <= k <= n:
            new["stages"][k - 1] = item["stage"]
    if got.get("files"):
        by_path = {f["path"]: i for i, f in enumerate(new["files"])}
        for f in got["files"]:
            if f["path"] in by_path:
                new["files"][by_path[f["path"]]] = f
            else:
                new["files"].append(f)
    if (got.get("setup_code") or "").strip():
        new["setup_code"] = got["setup_code"]
    drop = {int(k) for k in got.get("drop_stages") or [] if 1 <= int(k) <= n}
    if drop and len(drop) < n:
        if new["format"] == "codebase":
            # A later stage's reference_files build on a dropped stage's changes; carry them forward.
            carry: dict[str, str] = {}
            kept = []
            for j, st in enumerate(new["stages"], 1):
                if j in drop:
                    carry.update(files_dict(st["reference_files"]))
                    continue
                if carry:
                    st["reference_files"] = [{"path": p, "content": c} for p, c in {**carry, **files_dict(st["reference_files"])}.items()]
                    carry = {}
                kept.append(st)
            new["stages"] = kept
        else:
            new["stages"] = [st for j, st in enumerate(new["stages"], 1) if j not in drop]
    budgets = got.get("budgets") or []
    if len(budgets) == len(new["stages"]) and all(b > 0 for b in budgets):
        for st, b in zip(new["stages"], budgets):
            st["time_budget_minutes"] = b
    await progress("Re-checking the revised stages against the tests...")
    problems = await verify(new, workdir)
    if serious(new, problems):
        log.warning("targeted revision broke the plan: %s", problems)
        return None
    finalize(new)
    if new["format"] == "notebook":
        await _verify_notebook(new, workdir)
    return new, problems


async def _write_and_verify(prompt: str, workdir: Path, cwd: str, tools, progress, kept: list[dict] | None = None,
                            flags: dict | None = None) -> tuple[dict, list[str]]:
    try:
        plan = await llm.ask_json(PLAN_SYSTEM, prompt, PLAN_SCHEMA, model=llm.PLAN_MODEL, effort=llm.PLAN_EFFORT, timeout=llm.PLAN_TIMEOUT, cwd=cwd, tools=tools)
    except llm.LLMError as e:
        if llm.PLAN_MODEL == llm.FALLBACK_PLAN_MODEL:
            raise
        log.warning("plan generation failed (%s); retrying with %s", e, llm.FALLBACK_PLAN_MODEL)
        await progress("That took too long; retrying with a faster model...")
        plan = await llm.ask_json(PLAN_SYSTEM, prompt, PLAN_SCHEMA, model=llm.FALLBACK_PLAN_MODEL, timeout=llm.PLAN_TIMEOUT, cwd=cwd, tools=tools)
    merge_kept_files(plan, kept)
    plan.update(flags or {})

    await progress("Running the reference solution against the tests...")
    original = json.loads(json.dumps(plan))
    problems = await verify(plan, workdir)
    if serious(plan, problems):
        log.warning("plan problems: %s", problems)
        await progress(f"Found {len(problems)} problem(s) in the generated tests, fixing...")
        repair_prompt = (
            prompt
            + "\n\nHere is a plan you wrote earlier:\n"
            + json.dumps(original)
            + "\n\nRunning it found these problems:\n- "
            + "\n- ".join(problems[:30])
            + "\n\nReturn the corrected full plan. Fix the reference work or the tests, whichever is wrong."
        )
        try:
            fixed = await llm.ask_json(PLAN_SYSTEM, repair_prompt, PLAN_SCHEMA, model=llm.PLAN_MODEL, effort=llm.PLAN_EFFORT, timeout=llm.PLAN_TIMEOUT, cwd=cwd, tools=tools)
            merge_kept_files(fixed, plan["files"])  # in case it returned only some files again
            fixed.update(flags or {})
            await progress("Re-checking the fixed tests...")
            problems2 = await verify(fixed, workdir)
            if len(problems2) <= len(problems):
                plan, problems = fixed, problems2
        except llm.LLMError as e:
            log.warning("repair failed: %s", e)
    elif problems:
        log.info("dropped failing tests: %s", problems)
    finalize(plan)
    if plan["format"] == "notebook":
        # The repair round may have rerun setup with different code; make sure data matches the final plan.
        await _verify_notebook(plan, workdir)
    return plan, problems
