"""Go to definition, find references and hover docs for the editor, using jedi."""

import threading
from pathlib import Path

import jedi

from . import runner


def _script(root: Path, path: str | None, source: str) -> jedi.Script:
    # A notebook cell isn't a file; give it a made-up path in the folder so its imports resolve.
    script_path = root / (path or "__cell__.py")
    return jedi.Script(source, path=str(script_path), project=jedi.Project(str(root)))


def _rel(root: Path, name) -> str | None:
    """Repo-relative path of a jedi result, or None if it lives outside the project (stdlib, packages)."""
    if not name.module_path:
        return None
    try:
        return Path(name.module_path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


_lock = threading.Lock()  # the mirror folder is rewritten per request; one at a time


def nav(root: Path, files: dict[str, str] | None, action: str, path: str | None, source: str, line: int, column: int) -> dict:
    """line is 1-based, column 0-based (jedi's convention).
    files: the codebase's files to mirror into root first; None when root already holds them (notebook)."""
    with _lock:
        try:
            return _nav(root, files, action, path, source, line, column)
        except Exception as e:  # jedi can choke on half-typed code; the editor just shows nothing
            return {"results": [], "text": "", "error": str(e)[:300]}


def _nav(root: Path, files, action: str, path, source: str, line: int, column: int) -> dict:
    if files is not None:
        runner.write_repo(root, files)
    elif path:
        p = (root / path).resolve()
        if p.is_relative_to(root.resolve()):
            p.write_text(source)
    script = _script(root, path, source)
    lines = source.splitlines() or [""]
    line = max(1, min(line, len(lines)))
    column = max(0, min(column, len(lines[line - 1])))

    if action == "definition":
        out = []
        names = script.goto(line, column, follow_imports=True, follow_builtin_imports=False)
        for n in names:
            rel = _rel(root, n)
            if n.line is None:
                continue
            if rel is None:
                continue
            out.append({"path": rel, "line": n.line, "column": n.column})
        if not out and names:
            # Definition outside the project (stdlib, pandas): say where instead of jumping.
            n = names[0]
            return {"results": [], "external": f"{n.full_name or n.name} ({n.module_name})"}
        return {"results": out}

    if action == "references":
        out = []
        for n in script.get_references(line, column, include_builtins=False):
            rel = _rel(root, n)
            if rel is None or n.line is None:
                continue
            out.append({"path": rel, "line": n.line, "column": n.column, "length": len(n.name)})
        return {"results": out[:300]}

    if action == "complete":
        out = []
        for c in script.complete(line, column)[:300]:
            out.append({"label": c.name, "type": c.type, "replace": len(c.name) - len(c.complete)})
        return {"items": out}

    if action == "hover":
        names = script.help(line, column) or script.infer(line, column)
        if not names:
            return {"text": ""}
        n = names[0]
        sigs = [s.to_string() for s in n.get_signatures()][:2]
        doc = n.docstring(raw=True).strip()
        where = _rel(root, n) or n.module_name
        head = "\n".join(sigs) if sigs else f"{n.type} {n.name}"
        text = f"```python\n{head}\n```\n"
        if where:
            text += f"*{where}*" + (f", line {n.line}" if n.line and _rel(root, n) else "") + "\n\n"
        if doc:
            text += doc[:1500]
        return {"text": text}

    return {"error": "unknown action"}
