# How the interviewer behaves

This file explains the rules the AI interviewer follows: when it talks, when it stays quiet, when a stage counts as done, and how you get graded. The rules live in `server/session.py` (timers, triggers, stage changes) and `server/prompts.py` (what the model is told).

## The split between code and model

Code decides **when the interviewer is asked to act** and **which actions it may take**. The model (`claude -p`) decides **what to say**, or to say nothing.

Example: when your tests all pass, code marks the stage solved. The model can't decide a stage is solved when the tests fail. Likewise, the model can't skip you to the next level early unless you asked for that or time forced it.

## 1. Before the interview: research, then the plan

### Research (`server/research.py`)
Unless you turn it off, a `claude -p` agent with web search and web fetch looks for real reports of this interview first. It searches LeetCode Discuss, Glassdoor, Blind, Reddit, 1point3acres, and interview-prep sites. It tags every reported question with how close it is to your target and gives it a weight:

| weight | source |
|---|---|
| 5 | same company and same role (or the exact assessment), recent |
| 4 | same company, close role, or same role but older |
| 3 | same company, different role, same round type |
| 2 | similar company, similar role |
| 1 | general reports for that round type |

It widens the search only when the closer kind turns up little. Then it recommends a format and a concrete problem, preferring a close variant of the highest-weight reported question, in the company's domain. Example: for a Stripe bug squash it suggested a payments ledger project with pagination, refund, idempotency, and webhook-signature bugs.

You see the sources and the process summary in the lobby before you start. You don't see the reported questions, because they would give the problem away.

### Attached files
Files you attach are saved in `sessions/<id>/inputs/`. Text files under 40 KB go straight into the prompt. For the rest (PDFs, images, large files), the agents get the path and open them with the Read tool. Your materials count for more than anything found online.

### Writing the plan (`server/planner.py`)
`claude -p` (Opus) writes one plan from your request, the research, and your files. There are three formats:

- **coding**: one Python file with tests. Used for algorithm questions, multi-level OA problems like CodeSignal, and SQL-in-Python.
- **codebase**: a small multi-file project you haven't seen (6-12 files, 350-800 lines, standard library only). The bugs are already in it. Each stage is a ticket. Bug tickets read like bug reports: what happened, expected vs actual, no file named. Feature tickets read like a spec and touch 2 or more files.
- **notebook**: CSV data plus questions that each have one correct number. The notebook runs in a folder shown in a file panel: CSVs open as a table preview, and `.py`/`.md`/`.sql` files open in an editor and save to disk. The data is generated, or, if you attach a CSV/Excel/JSON/Parquet file, your file is copied to `data/<name>` and the questions are built on it. The plan can also add helper files, for example a `metrics.py` with a planted bug that one question asks you to fix. Edited modules reload automatically in the kernel.

For each stage the plan includes:

- the problem or ticket text
- a time budget (all budgets add up to about 85% of the interview)
- reference work: a solution file, changed project files, or a reference answer
- tests
- answers to likely clarifying questions
- 3 hints, from a light nudge to nearly the approach
- 1-2 follow-up questions
- a rubric for "exceeds", "meets", and "below"

### Checking the plan by running it
- **Coding:** the stage-k reference solution must pass every test from stages 1 to k.
- **Codebase:** two checks. Before stage k's change, at least one of its tests must fail, so the test really reproduces the bug or needs the feature. After applying the reference changes for stages 1 to k, all tests from stages 1 to k must pass.
- **Notebook:** the data script runs, and each reference solution's `ANSWER` becomes the ground truth. If a stage fixes a helper file, its reference answer is computed with that fix applied.

If the problems are serious (code won't load, a stage has fewer than 2 working tests, or a stage's tests already pass on the original code), the plan goes back to the model once to be fixed. Otherwise the failing tests are just deleted. A stage that still can't work is removed, so you never see a broken stage.

### Generate similar (`server/variants.py`)
A second problem from the same request is easy to make badly: the model reuses the same shape, the same kind of bugs, and a synonym domain ("Q&A board" becomes "forum"). The variant pipeline exists to prevent that:

1. **Gather.** Every earlier problem made from this request (they share a `family` id in the library), with its stages, file names and class/function names, plus your report from each attempt (stage ratings, scores, "what to practice").
2. **Brief** (Sonnet, about 1 minute). The model lists, concretely:
   - what has been tested (domain, each bug's mechanic, each feature's shape, stage order)
   - what this round type tests that hasn't been covered yet, using the research
   - your weak spots, taken from your reports
   It then lays out the new problem: a different product area and data model, a high-weight reported question not used yet, and a stage list. Exactly one stage drills a weak spot, using a different mechanic. The other stages each cover something untested. The brief also lists names, entities, bug mechanics and ticket styles that must not come back.
3. **Write and verify** as usual, with the brief added to the plan writer's prompt.
4. **Check.** Code computes how many class, function and module names are reused. A model judges whether a candidate would feel it's the same problem in different clothes: same domain, same bug mechanic, same feature shape, same stage sequence, or reused names. If either check flags it, the plan is rewritten once, with the overlaps listed.

**Options** (a dialog opens when you press Generate similar):
- **Close:** the same skills, kinds of bugs and task shapes again, in new code with a new domain. The check only blocks copies: the same domain, reused names, or an identical ticket.
- **Balanced** (the default): the behaviour described above.
- **Very different:** as much new ground as possible, even compared with old problems.
- **Weak-spot stage:** on or off.
- **Anything specific?:** free text, for example "more pagination bugs".
- **Length.**

**Recency:** each earlier problem is labelled with how long ago it was made and last practiced. Problems untouched for longer than a cutoff are marked stale. You set the cutoff in the dialog ("Repeat what problems tested after N days"); it defaults to 7 and the browser remembers your choice. Except in Very different mode, what they covered may be tested again.

The lobby shows "Why this problem": a short pitch, and the weak spots it drills. It doesn't show the stage ideas, because they would give the bugs away.

## 2. Stages and phases

Each stage has two phases:

| Phase | What you do | How it ends |
|---|---|---|
| **working** | solve the stage | coding and codebase: all tests in scope pass (visible, hidden, and earlier stages' tests). Notebook: you state an answer and/or press Submit, and the interviewer checks it against the ground truth. |
| **followup** | answer 1-2 questions about your solution (complexity, tradeoffs, how you'd validate) | the interviewer moves you on, or after about 5 minutes the system makes it move on |

The next stage unlocks when the follow-up ends. In coding interviews, earlier tests keep running, so a later change that breaks Level 1 shows up.

## 3. When the interviewer gets called

Every call has one or more **triggers**. There are three kinds:

**You addressed it. It always gets called, and nearly always answers.**
- You type in chat.
- You say something that sounds like a question ("should I...", "can I...", "is it okay...").
- You say anything while it's waiting for your answer, for example after it asked a follow-up question.
- You press Submit (notebook).

**The system needs something. It always gets called.**
- Stage solved: it acknowledges and asks the first follow-up.
- 10 and 5 minutes left: it tells you.
- Stage at 160% of its budget (not on the last stage): it moves you on and marks the stage "timed out".
- Follow-up running long: it wraps up.
- Time's up: it ends the interview.

**Proactive. It may speak, but usually doesn't.**

| Trigger | When (with "Speaks up: Sometimes") | What it should do |
|---|---|---|
| think-aloud | you stop talking for 2 seconds | usually stay quiet. Speaks if you laid out an approach and paused, or said something clearly wrong that will waste your time |
| idle | no typing or talking for ~110 s | light check-in: "what are you thinking about?" |
| silent coder | typing for ~4 min without explaining | ask you to walk through your approach |
| code look | every ~2.5 min of active typing, if code changed a lot | quiet unless it sees a wrong approach or misread requirement; then one leading question |
| big paste | 250+ characters appear at once | may ask you to explain it |
| stuck | same tests failed 3 runs in a row, 4+ min into the stage | a question pointing at the failing case; a real hint only if needed |
| over budget | stage passes 100% of its budget | if you're close, lets you continue; if stuck, offers a hint |

"Speaks up: Rarely" stretches every wait by 1.6x. "Often" shrinks it to 0.65x.

## 4. Rules that stop it from talking over you

- One model call at a time. Events that come in during a call get combined into the next one.
- Proactive triggers are dropped if you spoke in the last 4 seconds, or if the interviewer finished talking less than 40 seconds ago (70 s for "Rarely", 25 s for "Often").
- Each proactive trigger has a per-stage cap (for example, at most 4 idle check-ins per stage).
- Your mic pauses while the interviewer talks, so it doesn't hear itself.
- Speech gets grouped: it waits for 2.2 seconds of quiet before handing what you said to the interviewer.

## 5. Codebase rounds

The interviewer sees the list of files, which file you have open (and its contents), and a diff of everything you've changed. It grades how you work: reproduce the bug, read the code, form a hypothesis, make a small fix, then check it. If you start editing at random, it asks what your hypothesis is. Telling you which file to look at counts as a hint.

## 6. Hints

A probing question ("what happens when the list is empty?") is free. Only handing over the next hint from the plan counts, and the model must mark it as `give_hint`, which the system counts. It won't give code or the answer, even if you ask.

## 7. Grading

**Per stage**, the system first computes a rating from facts:

- **exceeds**: solved in 75% or less of the budget with 0 hints
- **meets**: solved within 125% of the budget with at most 1 hint
- **below**: not solved, 2+ hints, or more than 125% of the budget

The interviewer then moves that up or down by at most one level, based on code quality, communication, and follow-up answers. It also writes a short evidence note.

**At the end**, Opus reads the plan, the hire bar, every stage record, the interviewer's private notes, the full transcript, and your final code. It writes:

- a recommendation (Strong Hire to No Hire), measured against the plan's hire bar
- 5 scores out of 4. Coding: problem solving, code quality, testing and debugging, communication, speed. Codebase: navigating unfamiliar code, debugging method, correctness of fixes and features, communication, speed. Notebook: data handling, analytical correctness, insight, communication, speed.
- a table of stages, strengths, what to practice, and specific moments with timestamps and what a strong candidate would have done

Everything is saved in `sessions/<date>-<id>/`: `report.md`, and `session.json` with the plan, transcript, and code.
