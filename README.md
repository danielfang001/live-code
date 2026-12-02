# Live Code Interview

Practice live coding interviews with an AI interviewer that watches your code, listens to you think out loud, talks back, and grades you at the end.

## Setup

You need:

- **Claude Code**, installed and logged in. The interviewer, the problem writer and the grader all run through `claude -p`, so they use your Claude subscription. No API key needed. Install: `npm install -g @anthropic-ai/claude-code`, then run `claude` once to log in.
- **uv** (Python package manager): `curl -LsSf https://astral.sh/uv/install.sh | sh`
- **Chrome or Edge.** Speech recognition only works there.
- Headphones, so the mic doesn't pick up the interviewer's voice.

Then:

```bash
git clone https://github.com/danielfang001/live-code.git
cd live-code
uv sync
uv run uvicorn server.main:app --port 8765
```

Open **http://localhost:8765** and allow the microphone when asked.

The first problem takes a few minutes to generate (it searches the web and test-runs the problem). Problems you generate are saved in `library/` and your attempts in `sessions/`. Both stay on your machine and are not checked into git.

## Run it (after setup)

```bash
cd live-code
uv run uvicorn server.main:app --port 8765
```

## How a session goes

1. The main page lists your problems. Press **+ New problem** (top right) and describe the interview you want, e.g. "onsite bug squash" or "CodeSignal industry coding, 4 levels". Add the company and role if you have them. Attach anything useful: job description, recruiter email, questions you heard about (text, PDF, screenshots).
2. It searches for real reports of that company's interviews (same role first, then other roles at the company, then similar companies), then writes a problem modeled on them and checks it by running it. Before writing, it decides what each stage should test (for example debugging from a vague report, or making decisions when requirements are unclear) and how much the ticket spells out: **exact** (full API), **product** (what users want; you decide the design and ask about the edge cases), **symptom** (just a user complaint) or **open** (a discussion question). Most problems mix these. It also suggests a few random domains and avoids overused ones, so problems don't all look the same. It also sees a short summary of your saved problems and how your attempts went (stages, results, what to improve). That is only background: it may avoid repeating them, drill a weak spot, or give you something close to an earlier problem on purpose when that is what the company's round really tests. Then a second pass estimates how long each stage really takes a strong candidate, counting reading, talking, writing any tests they ask for and the follow-up questions. Each stage should take at most 70% of its time. If a stage is over, the problem is written again with that stage cut down. Cuts remove whole requirements; they never make a stage shorter by telling you where the bug is. The same pass flags tickets that give away more than their level should (like naming the helper functions to call) and has them rewritten. This takes about 3-6 minutes, or up to twice that if it has to be cut down; longer for codebase problems. Under **Options**: length, format, and untick "Research" to skip the search. Tick **Include concurrency and systems topics** (codebase only) to get a project that runs work at the same time: threads, `concurrent.futures`, asyncio, subprocesses, retries and timeouts, usually mixed with graph algorithms like dependency order and cycle checks (think CI task runner, crawler, job queue). Its bugs are things like races, lost exceptions in futures and work that runs one batch at a time. Tests for it are checked 3 times while the problem is made, and any test that passes only sometimes is dropped. **Generate similar** has the same option.
3. In the lobby you'll see what the problem is modeled on and the sources it found.
4. Press **Start interview** and work the problem:
   - **Codebase:** a multi-file project (12-18 files, about 1000-1500 lines, more than you can read in the time, so you search and skim like in a real repo) with a file tree, tabs, and search across files (⌘⇧F). Fix the reported bugs and build the features. **Run tests** checks the current ticket and all earlier ones. **Run this file** runs the open file. On a test file (`test_*.py`) it runs pytest on just that file, so you can run tests you wrote yourself.
   - **Stages the interviewer judges:** some tickets don't end when the tests pass, for example when you must write your own tests or make a design call. The ticket says so. Press **I'm done** (or say it) and the interviewer checks the hidden checks, your tests and your choices, then decides. It sees whether your tests fail on the code as it was before your change and pass now, which is what a good test for a bug does.
   - **AI-assisted:** (choose "AI-assisted" under Format, or the "AI-enabled coding round" example) you build one feature from a written spec, in parts that build on each other, with an AI coding assistant in the right column. The interviewer shrinks to a strip above it (its voice and captions work as usual; **Show all** opens the whole conversation, or drag the line between them). The assistant sees the project files and whatever you have selected, but not the spec, so paste in what it needs. Its changes appear as a diff under its answer and inside the file itself (red lines go, green lines come in; **Back to file** leaves it undecided, **In file** on the card shows it again), and nothing changes until you press **Apply** (Cmd/Ctrl+Z in the file undoes it). If you edited the file after it read it, Apply asks once more, because it replaces the whole file. The interviewer sees your whole conversation with the assistant and how long you looked at each change before applying it. It may ask you to walk through a change you applied quickly. Each part leaves a detail or two out of the spec on purpose; the AI will guess, and the hidden tests check the answer you would get by asking the interviewer. The report scores spec comprehension, planning before prompting, verification and debugging, staying in control of the AI, and communication. The assistant also works in Practice solo and with a partner.
   - **Coding:** Python editor. **Run tests** (⌘/Ctrl+Enter) runs visible and hidden tests. Hidden tests only show pass/fail. Passing all tests solves the level.
   - **Notebook:** a real Jupyter kernel with pandas, numpy, matplotlib, seaborn, scipy, and sklearn. Data files are in `data/`. Depending on the round, the data may be clean tables, messy tables or raw files to parse first (like gateway logs); the writer picks based on your request, the research and your earlier problems. Attached `.log` and `.pcap` files are copied into `data/` too. Shift+Enter runs a cell. ⤒▶ on a cell runs every cell from the top down to it, stopping at the first error. A change the interviewer or partner suggests for a cell shows as a diff inside that cell. Say or type your answer, then press **Submit answer**.
5. Talk. Your speech is transcribed. The interviewer answers clarifying questions, asks follow-ups, nudges you when you're stuck, and keeps time. You can also type in the chat box.
6. When time runs out, all stages are done, or you press **End**, you get a feedback report.

What it says is spoken aloud and also shown as captions at the bottom of the editor. Captions never block the mouse: you can click and scroll through them, and they turn see-through when your pointer is over them. Turn them off with **CC**. Press Esc to stop it talking.

## Settings (optional environment variables)

| Variable | Default | What it does |
|---|---|---|
| `LIVECODE_TURN_MODEL` | `sonnet` | model for live replies (fast) |
| `LIVECODE_TURN_EFFORT` | `low` | reasoning effort for live replies |
| `LIVECODE_PLAN_MODEL` | `opus` | model that writes the problem |
| `LIVECODE_REPORT_MODEL` | `opus` | model that writes the feedback |
| `LIVECODE_RESEARCH_MODEL` | `sonnet` | model that does the web research |
| `LIVECODE_AI_MODEL` | `sonnet` | the AI assistant in AI-assisted rounds |

## Files

- `server/session.py`: the interview engine (timers, triggers, stage changes, grading)
- `server/prompts.py`: what the interviewer is told
- `server/research.py`: searches for real interview reports
- `server/planner.py`: writes and verifies the problem
- `server/runner.py`: runs your code and the tests
- `server/notebook.py`: the Jupyter kernel
- `server/workspace.py`: the notebook's folder (file list, data previews, uploaded datasets)
- `web/`: the browser UI
- `DESIGN.md`: how the interviewer decides when to talk and when to move on
- `sessions/`: saved transcripts, plans, and reports

## Your problem library

Every generated problem is saved in `library/` and listed under **Your problems** on the main page. Each one shows its format, company, length, and your last result; **Details** shows what it's modeled on and your original request. Press **Practice** to redo it without generating it again. The interviewer's style and how often it speaks up are set from the button next to **+ New problem** (remembered in your browser); they apply to new problems and to Practice. Click **See feedback** (or a colored mark, or a row under **All N attempts**) to reopen the full feedback page from that attempt. **⋯** has **Generate similar** and **Delete** (click Delete twice). Saved transcripts and reports stay in `sessions/`. The report page also has **Practice this problem again**.

**Generate similar** writes a new, different problem from the same request: same prompt, company, role, format and attached files. It reuses the earlier research and tells the writer which problems it already made from that request, so you get a new scenario and new tickets instead of a copy. The report page has the same button.

**Practice with a partner** (also next to Start interview): same problem, mic and voice, but the other person is a practice partner on your side. Ask anything, including the details a vague ticket leaves out, and get hints or the approach for free. If you ask it for code ("write it", "fix it for me"), it writes it as a suggested change to your file (up to 60 lines) with Apply and Reject. Now and then it gives a tip for the real interview ("say your plan before coding"). It never pushes you on because of time. **Pause** and **Next stage** work like solo practice below, and the partner stays available while paused. The report still compares you to the real bar, and says how much help you needed so you know what to practice. These attempts are marked "with partner" in Your problems.

**Practice solo** (next to Start interview, on the page that describes the problem): same problem and tests, but no interviewer joins. The chat panel, mic and voice are hidden. **Pause** stops the timer and **Resume** restarts it; paused time doesn't count toward stage times or the report. **Next stage** moves on once you've passed; before that the button says **Skip stage** and needs a second click. You still get a report at the end, judged only on your work, tests and time (no Communication score). Solo attempts are marked "solo" in Your problems.

In both practice modes, **End** asks whether you want feedback. **End with feedback** writes the report as usual (about a minute). **End without feedback** skips it and takes you back to your problems; the attempt is still listed, as "no report". **Save and exit** stops the clock and saves everything (code, files, notebook cells, chat, which stage you're on). It shows under **Unfinished practice** at the top of Your problems with **Resume** and **Discard**, and it survives a server restart. Resuming starts the clock where you left off; in a notebook the kernel is new, so run your cells again (⤒▶ runs from the top). A practice tab left closed for 15 minutes is saved this way too, instead of being ended.

**Regenerate** (on the screen that shows the problem before you start): if you don't like the problem, open "Not the problem you want? Regenerate it", optionally say what should be different, and press Regenerate. It writes a new problem from the same request and settings, reusing the research. The writer sees the rejected draft and your comment, so it won't repeat it; your comment outranks its other choices except the format and length. For a codebase problem, **Keep the same codebase** (on by default) keeps the project and writes only new tickets and bugs on it: the old bugs are taken out, new ones planted, and only the changed files are rewritten, so it's faster. Untick it for a whole new project. By default the rejected problem is removed from Your problems (only if you haven't practiced it). For a "Generate similar" problem, the rejected draft is also added to the list of problems to stay away from.

## Pointing at code

- **You to the interviewer:** select code in any editor or notebook cell. The interviewer sees what you selected, so you can ask "why does this fail?" without naming the line. Your message in the chat shows what you had selected.
- **The interviewer to you:** when it refers to specific lines, it marks them in orange with its name at the end of the first line. Nothing moves: your file, scroll position and cursor stay put. A small popup at the top right of the editor says "Tomas highlighted tests/test_scheduler.py, lines 21-30" with a **Go there** button; it disappears on its own after 20 seconds. To remove the orange marking, click ✕ on the popup or press Esc in the editor (it also fades after 90 seconds). The "pointed at ..." link under the interviewer's message also takes you there. It won't highlight the exact buggy line unless it is giving you a hint.
- **The interviewer suggesting a change to your code (rare):** it can suggest a small edit, like adding a missing import or fixing a typo or messy indentation you left behind, usually because you asked. It never writes the solution or fixes the bug you are supposed to find, and suggestions are capped at 6 lines. The suggestion shows as a diff under its message with **Apply** and **Reject**, and a popup ("Tomas suggested a change to scheduler.py, line 1") with a **Review** button that shows the change inside the file. Nothing changes until you press Apply; the applied lines then get the orange marking, and Cmd/Ctrl+Z undoes it in one step. If you changed those lines in the meantime, Apply says it can't. The interviewer sees whether you applied or rejected it.
- Each file tab remembers its scroll position and cursor when you switch away and back.

## Code navigation

Suggestions pop up as you type, and after a "." (Ctrl+Space shows them anytime). In a notebook they come from the running kernel, so `df.` lists that DataFrame's real columns and methods, and `df['` lists its columns; before you've run anything, or while a cell is running, they come from reading the code instead. In the codebase and notebook editors: ⌘/Ctrl-click or F12 goes to a definition, even in another file. Shift+F12 lists every place a name is used. Hovering a name shows its signature and docstring. The server works these out with jedi.
