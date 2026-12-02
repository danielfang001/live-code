"""Searches the web for real interview reports before the problem is written."""

import logging

from . import llm

log = logging.getLogger("livecode.research")

RESEARCH_SYSTEM = """You research real technical interviews so a practice simulator can build a realistic problem. You have web search and web fetch. Today's date matters: prefer reports from the last 2-3 years.

STEPS
1. Work out the target: company, role, level, and which round (online assessment, phone screen, onsite coding, bug squash, data/analytics, etc.) from the request.
2. Search for reported interview questions and round formats for that exact company + role. Good sources: LeetCode Discuss, Glassdoor, Blind, Reddit (r/cscareerquestions, r/leetcode, r/datascience), 1point3acres, interviewing.io, tryexponent, igotanoffer, prepfully, company engineering blogs and official interview-prep pages, CodeSignal / HackerRank docs for the assessment format.
3. If there is little for that exact role, widen in this order and label each finding: other engineering roles at the same company, then the same role at similar companies (same industry or size, same interview style), then general reports for that round type.
4. Open a few of the most relevant pages to get real detail (what was asked, how many parts, what the follow-ups were, time limit, environment, whether AI tools were allowed).
5. Stop after roughly 6-10 searches/fetches. Don't pad: if you found little, say so and set confidence low.

WEIGHTING
weight 5 = same company + same role (or the exact assessment), recent, detailed.
weight 4 = same company, close role, or same role but older.
weight 3 = same company, different role, same round type.
weight 2 = similar company + similar role.
weight 1 = general/generic.

RECOMMENDATION
Then recommend ONE problem for the simulator, matched to the request and the duration:
- format "coding": algorithm or implementation problem in one Python file with unit tests (includes multi-level "progressive" OA problems like CodeSignal's industry coding framework).
- format "codebase": a small multi-file Python project where the candidate fixes reported bugs and adds features (bug squash, "work in an existing codebase", practical / integration rounds).
- format "notebook": data analysis in Jupyter with pandas.
Base the recommended problem on the most frequently or most recently reported questions with the highest weight: a close variant of a real reported question is ideal. Keep the domain realistic for the company (a payments company gets payments-flavored problems). Describe it concretely: domain, stages/parts and what each adds, the twists and follow-ups real candidates reported, and what interviewers at this company reportedly evaluate.
Respect what the user explicitly asked for (format, round type, difficulty) over what you found. Materials the user attached (job description, recruiter notes, questions they were told about) outrank anything you find online.
Finally, list in "sources" every page you actually used, with a short title."""

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "company": {"type": "string"},
        "role": {"type": "string"},
        "round": {"type": "string"},
        "interview_process": {"type": "string", "description": "What this company's process and this round look like: platform, length, number of parts, rules."},
        "evaluation_focus": {"type": "string"},
        "reported_questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "source_url": {"type": "string"},
                    "source_type": {"type": "string", "enum": ["same_role", "same_company_other_role", "similar_company_role", "general"]},
                    "when": {"type": "string"},
                    "weight": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["summary", "source_url", "source_type", "when", "weight"],
            },
        },
        "recommended_format": {"type": "string", "enum": ["coding", "codebase", "notebook"]},
        "recommended_problem": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "url": {"type": "string"}},
                "required": ["title", "url"],
            },
        },
    },
    "required": [
        "company", "role", "round", "interview_process", "evaluation_focus",
        "reported_questions", "recommended_format", "recommended_problem", "confidence", "sources",
    ],
}


def request_text(config: dict) -> str:
    lines = [f"Request: {config['prompt']}"]
    if config.get("company"):
        lines.append(f"Company: {config['company']}")
    if config.get("role"):
        lines.append(f"Role / level: {config['role']}")
    lines.append(f"Interview length: {config['duration']} minutes")
    fmt = config.get("format", "auto")
    if fmt == "ai":
        lines.append('The user chose an AI-assisted coding round (the candidate builds a feature from a spec with an AI assistant). '
                     'Look for reports of AI-enabled / AI-assisted interviews at this company; recommend format "codebase".')
    elif fmt != "auto":
        lines.append(f'The user chose format "{fmt}"; recommend that format.')
    return "\n".join(lines)


async def research(config: dict, cwd: str, materials: str = "") -> dict | None:
    prompt = request_text(config)
    tools = ["WebSearch", "WebFetch"]
    if materials:
        prompt += "\n\n" + materials + "\n\nUse these materials to sharpen your searches (company, team, role, stack, round type)."
        tools += ["Read", "Glob", "Grep"]
    try:
        return await llm.ask_json(
            RESEARCH_SYSTEM, prompt, RESEARCH_SCHEMA,
            model=llm.RESEARCH_MODEL, timeout=420, cwd=cwd, tools=tools,
        )
    except Exception as e:
        log.warning("research failed: %s", e)
        return None


def brief(r: dict) -> str:
    """Text handed to the problem writer."""
    qs = sorted(r["reported_questions"], key=lambda q: -q["weight"])
    lines = [
        f"RESEARCH (confidence {r['confidence']}): {r['company']} / {r['role']} / {r['round']}",
        f"Process: {r['interview_process']}",
        f"What interviewers evaluate: {r['evaluation_focus']}",
        "Reported questions (weight 5 = same company and role, 1 = generic):",
    ]
    for q in qs[:12]:
        lines.append(f"- [w{q['weight']}, {q['source_type']}, {q['when']}] {q['summary']}")
    lines.append(f"Recommended format: {r['recommended_format']}")
    lines.append(f"Recommended problem: {r['recommended_problem']}")
    return "\n".join(lines)
