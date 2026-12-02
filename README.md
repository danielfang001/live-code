# Live Code Interview

Practice live coding interviews with an AI interviewer that watches your code, listens to you think out loud, talks back, and grades you at the end.

## Setup

You need:

- **Claude Code**, logged in (`npm install -g @anthropic-ai/claude-code`, then run `claude` once). Everything runs through `claude -p` on your subscription; no API key.
- **uv**: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- **Chrome or Edge** (speech recognition only works there), and headphones.

```bash
git clone https://github.com/danielfang001/live-code.git
cd live-code
uv sync
uv run uvicorn server.main:app --port 8765
```

Open http://localhost:8765 and allow the microphone. Problems are saved in `library/` and attempts in `sessions/`; both stay local.

## How it works

1. Press **+ New problem** and describe the interview, e.g. "IMC onsite bug squash". Add company, role, and any attachments (job description, recruiter email, PDFs, screenshots).
2. It searches for real reports of that interview, writes a problem modeled on them, and test-runs it. This takes 3-6 minutes (longer for codebases).
3. Press **Start interview**, talk through your work, and get a feedback report at the end.

Formats:

- **Codebase:** a 12-18 file project with bugs to fix and features to add. **Run tests** checks the current ticket and earlier ones.
- **Coding:** one Python file with visible and hidden tests.
- **Notebook:** a Jupyter kernel with pandas, numpy, sklearn and the data in `data/`. ⤒▶ runs all cells from the top.
- **AI-assisted:** build a feature from a spec with an AI coding assistant beside you. The interviewer watches how you use it.

The interviewer speaks, shows captions (**CC** toggles them, Esc stops it talking), and can highlight lines or suggest small edits you **Apply** or **Reject**. Select code to show it what you mean.

## Practice modes

From a problem's page:

- **Practice solo:** no interviewer. **Pause** stops the clock.
- **Practice with a partner:** a helper on your side that gives hints and writes code when asked.

**End** offers **End with feedback**, **End without feedback**, or **Save and exit**. Saved sessions show under **Unfinished practice** on the home page and survive a server restart.

On the home page, each problem has **Practice** and a **⋯** menu with **Generate similar** (new problem from the same request) and **Delete**. Interviewer style is set from the top bar.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `LIVECODE_TURN_MODEL` | `sonnet` | live replies |
| `LIVECODE_TURN_EFFORT` | `low` | reasoning effort for live replies |
| `LIVECODE_PLAN_MODEL` | `opus` | writes the problem |
| `LIVECODE_REPORT_MODEL` | `opus` | writes the feedback |
| `LIVECODE_RESEARCH_MODEL` | `sonnet` | web research |
| `LIVECODE_AI_MODEL` | `sonnet` | assistant in AI-assisted rounds |

## Files

- `server/session.py`: interview engine (timers, stages, grading)
- `server/prompts.py`: what the interviewer is told
- `server/research.py`, `server/planner.py`: research and problem writing
- `server/runner.py`, `server/notebook.py`: running code and the Jupyter kernel
- `web/`: browser UI
- `DESIGN.md`: how the interviewer decides when to talk
