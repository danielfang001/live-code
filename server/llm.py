"""Thin wrapper around `claude -p` that returns structured JSON."""

import asyncio
import json
import logging
import os

log = logging.getLogger("livecode.llm")

CLAUDE_BIN = os.environ.get("LIVECODE_CLAUDE_BIN", "claude")
TURN_MODEL = os.environ.get("LIVECODE_TURN_MODEL", "sonnet")
TURN_EFFORT = os.environ.get("LIVECODE_TURN_EFFORT", "low")
PLAN_MODEL = os.environ.get("LIVECODE_PLAN_MODEL", "opus")
REPORT_MODEL = os.environ.get("LIVECODE_REPORT_MODEL", "opus")
PLAN_EFFORT = os.environ.get("LIVECODE_PLAN_EFFORT", "low") or None
PLAN_TIMEOUT = float(os.environ.get("LIVECODE_PLAN_TIMEOUT", "900"))  # a 1000-1500 line codebase takes a while to write
FALLBACK_PLAN_MODEL = os.environ.get("LIVECODE_FALLBACK_PLAN_MODEL", "sonnet")
AI_MODEL = os.environ.get("LIVECODE_AI_MODEL", "sonnet")  # the candidate's AI assistant in AI-assisted rounds
AI_EFFORT = os.environ.get("LIVECODE_AI_EFFORT", "low") or None
RESEARCH_MODEL = os.environ.get("LIVECODE_RESEARCH_MODEL", "sonnet")


class LLMError(Exception):
    pass


async def ask_json(
    system: str,
    prompt: str,
    schema: dict,
    *,
    model: str,
    timeout: float,
    cwd: str,
    effort: str | None = None,
    tools: list[str] | None = None,
) -> dict:
    args = [
        CLAUDE_BIN,
        "-p",
        "--model", model,
        "--no-session-persistence",
        "--disable-slash-commands",
        "--system-prompt", system,
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
    ]
    if effort:
        args += ["--effort", effort]
    if tools:
        args += ["--allowedTools", *tools, "--tools", *tools]
    else:
        # Last, because it takes a variable number of values: "" means no tools.
        args += ["--tools", ""]

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        # A whole codebase problem in one answer can pass the default output limit.
        env={**os.environ, "CLAUDE_CODE_MAX_OUTPUT_TOKENS": os.environ.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "64000")},
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout)
    except (asyncio.TimeoutError, TimeoutError):
        proc.kill()
        raise LLMError(f"claude -p timed out after {timeout}s")

    if proc.returncode != 0 and not out:
        raise LLMError(f"claude -p failed ({proc.returncode}): {err.decode()[-800:]}")
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise LLMError(f"claude -p returned non-JSON: {out.decode()[-800:]}")
    if data.get("is_error"):
        raise LLMError(f"claude -p error: {str(data.get('result'))[:800]}")

    result = data.get("structured_output")
    if result is None:
        text = data.get("result") or ""
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            raise LLMError(f"no JSON in claude output: {text[:500]}")
        result = json.loads(text[start : end + 1])
    log.info("claude %s: %.1fs, $%.4f", model, data.get("duration_ms", 0) / 1000, data.get("total_cost_usd", 0))
    return result
