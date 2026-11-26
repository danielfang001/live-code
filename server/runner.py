"""Runs candidate Python code and test snippets in a subprocess."""

import asyncio
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

HARNESS = r'''
import contextlib, io, json, os, signal, sys, time, traceback

spec = json.load(open(sys.argv[1]))
out_path = sys.argv[2]
repo = spec.get("repo")
if repo:
    sys.path.insert(0, repo)
    os.chdir(repo)

def _purge_repo_modules():
    # Fresh imports for every test, so module-level state can't leak between tests.
    if not repo:
        return
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None) or ""
        if f.startswith(repo):
            del sys.modules[name]

class _Timeout(BaseException):
    pass

def _alarm(signum, frame):
    raise _Timeout()

signal.signal(signal.SIGALRM, _alarm)
result = {"load_error": None, "load_stdout": "", "results": []}
ns = {"__name__": "solution"}
buf = io.StringIO()
try:
    signal.setitimer(signal.ITIMER_REAL, spec["load_timeout"])
    if spec["code"] is not None:
        with contextlib.redirect_stdout(buf):
            exec(compile(spec["code"], "solution.py", "exec"), ns)
    signal.setitimer(signal.ITIMER_REAL, 0)
except BaseException as e:
    signal.setitimer(signal.ITIMER_REAL, 0)
    if isinstance(e, _Timeout):
        result["load_error"] = "Timed out while loading your code (infinite loop at top level?)"
    else:
        tb = traceback.format_exc(limit=6)
        result["load_error"] = tb
result["load_stdout"] = buf.getvalue()[-4000:]

if result["load_error"] is None:
    for t in spec["tests"]:
        _purge_repo_modules()
        tns = dict(ns)
        buf = io.StringIO()
        fname = "<test>"
        status, err, line = "passed", None, None
        t0 = time.time()
        try:
            signal.setitimer(signal.ITIMER_REAL, spec["test_timeout"])
            with contextlib.redirect_stdout(buf):
                exec(compile(t["code"], fname, "exec"), tns)
            signal.setitimer(signal.ITIMER_REAL, 0)
        except BaseException as e:
            signal.setitimer(signal.ITIMER_REAL, 0)
            frames = traceback.extract_tb(e.__traceback__)
            test_frames = [f for f in frames if f.filename == fname]
            if test_frames:
                ln = test_frames[-1].lineno
                lines = t["code"].splitlines()
                if ln and 0 < ln <= len(lines):
                    line = lines[ln - 1].strip()
            if isinstance(e, _Timeout):
                status, err = "timeout", f"Timed out after {spec['test_timeout']}s"
            elif isinstance(e, AssertionError):
                status, err = "failed", str(e) or "AssertionError"
            else:
                status = "error"
                err = "".join(traceback.format_exception_only(type(e), e)).strip()
                sol = [f for f in frames if f.filename == "solution.py" or (repo and f.filename.startswith(repo))]
                if sol:
                    fn = sol[-1].filename
                    if repo and fn.startswith(repo):
                        fn = os.path.relpath(fn, repo)
                    err += f"  ({fn} line {sol[-1].lineno})"
        result["results"].append({
            "name": t["name"],
            "status": status,
            "error": err,
            "line": line,
            "stdout": buf.getvalue()[-2000:],
            "ms": int((time.time() - t0) * 1000),
        })

with open(out_path, "w") as f:
    json.dump(result, f)
'''


async def _run(argv: list[str], cwd: Path, timeout: float, env: dict | None = None) -> tuple[int | None, str, str, bool]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
        return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace"), False
    except (asyncio.TimeoutError, TimeoutError):
        proc.kill()
        await proc.wait()
        return None, "", "", True


def write_repo(repo: Path, files: dict[str, str]):
    """Makes repo/ contain exactly these files."""
    if repo.exists():
        shutil.rmtree(repo)
    for path, content in files.items():
        dest = (repo / path).resolve()
        if not str(dest).startswith(str(repo.resolve())):
            continue  # ignore paths escaping the repo
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)


async def run_tests(workdir: Path, code: str | None, tests: list[dict], test_timeout: float = 3.0, files: dict[str, str] | None = None) -> dict:
    """tests: [{name, code}]. Single-file mode: code is exec'd first.
    Repo mode (files given): files are written to workdir/repo and tests import from it.
    Returns {load_error, load_stdout, results:[...]}"""
    tmp = workdir / ".runs"
    tmp.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex[:8]
    harness = tmp / "harness.py"
    if not harness.exists():
        harness.write_text(HARNESS)
    spec_path = tmp / f"spec_{rid}.json"
    out_path = tmp / f"out_{rid}.json"
    repo = None
    if files is not None:
        repo = workdir / "repo"
        write_repo(repo, files)
        code = None
    spec_path.write_text(json.dumps({
        "repo": str(repo.resolve()) if repo else None,
        "code": code,
        "tests": [{"name": t["name"], "code": t["code"]} for t in tests],
        "load_timeout": 5,
        "test_timeout": test_timeout,
    }))
    if code is not None:
        (workdir / "solution.py").write_text(code)
    total_timeout = 8 + test_timeout * max(1, len(tests))
    rc, out, err, timed_out = await _run([sys.executable, "-I", str(harness), str(spec_path), str(out_path)], workdir, total_timeout)
    try:
        if out_path.exists():
            return json.loads(out_path.read_text())
        if timed_out:
            return {"load_error": "Test run timed out", "load_stdout": "", "results": []}
        return {"load_error": (err or out)[-3000:] or "Test runner crashed", "load_stdout": "", "results": []}
    finally:
        spec_path.unlink(missing_ok=True)
        out_path.unlink(missing_ok=True)


async def run_script(workdir: Path, code: str, timeout: float = 10.0, filename: str = "solution.py", isolated: bool = True) -> dict:
    """isolated=False keeps the folder importable (notebook helper modules like metrics.py)."""
    path = workdir / filename
    path.write_text(code)
    argv = [sys.executable, "-I", filename] if isolated else [sys.executable, "-B", filename]
    rc, out, err, timed_out = await _run(argv, workdir, timeout)
    if timed_out:
        return {"ok": False, "stdout": "", "stderr": f"Timed out after {timeout}s", "timed_out": True}
    return {"ok": rc == 0, "stdout": out[-8000:], "stderr": err[-8000:], "timed_out": False}


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


async def run_repo_file(workdir: Path, files: dict[str, str], path: str, timeout: float = 15.0) -> dict:
    """Runs one file of the project as a script, with the project root importable."""
    repo = workdir / "repo"
    write_repo(repo, files)
    env = {**os.environ, "PYTHONPATH": str(repo.resolve()), "PYTHONDONTWRITEBYTECODE": "1"}
    if is_test_file(path):
        # A test file only defines functions; running it as a script prints nothing. Run pytest on it.
        argv = [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "--color=no", path]
        rc, out, err, timed_out = await _run(argv, repo, timeout * 2, env=env)
        if timed_out:
            return {"ok": False, "stdout": "", "stderr": f"Timed out after {timeout * 2:.0f}s", "timed_out": True, "pytest": True}
        lines = out.strip().splitlines()
        return {"ok": rc == 0, "stdout": out[-8000:], "stderr": err[-8000:], "timed_out": False,
                "pytest": True, "summary": lines[-1] if lines else ""}
    if path.endswith(".py") and "/" in path:
        # Run as a module so relative imports inside packages work.
        argv = [sys.executable, "-W", "ignore::RuntimeWarning", "-m", path[:-3].replace("/", ".")]
    else:
        argv = [sys.executable, path]
    rc, out, err, timed_out = await _run(argv, repo, timeout, env=env)
    if timed_out:
        return {"ok": False, "stdout": "", "stderr": f"Timed out after {timeout}s", "timed_out": True}
    return {"ok": rc == 0, "stdout": out[-8000:], "stderr": err[-8000:], "timed_out": False}


async def run_pytest(workdir: Path, files: dict[str, str], paths: list[str], dirname: str = "own_tests", timeout: float = 30.0) -> dict:
    """Runs pytest on some test files of a project copy. Returns {passed, failed, errors, summary, failures, timed_out}."""
    import re
    repo = workdir / dirname
    write_repo(repo, files)
    env = {**os.environ, "PYTHONPATH": str(repo.resolve()), "PYTHONDONTWRITEBYTECODE": "1"}
    argv = [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "--color=no", "--tb=line", *paths]
    rc, out, err, timed_out = await _run(argv, repo, timeout, env=env)
    if timed_out:
        return {"passed": 0, "failed": 0, "errors": 0, "summary": "timed out", "failures": [], "timed_out": True}
    lines = out.strip().splitlines()
    summary = lines[-1] if lines else (err.strip().splitlines() or ["no output"])[-1]
    def count(word):
        m = re.search(r"(\d+) " + word, summary)
        return int(m.group(1)) if m else 0
    failures = [l for l in lines if l.startswith(("FAILED", "ERROR"))][:10]
    return {"passed": count("passed"), "failed": count("failed"), "errors": count("error"),
            "summary": summary[:300], "failures": failures, "timed_out": False}
