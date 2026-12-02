"""The notebook's working folder: list files, preview data files, bring in uploaded data."""

import shutil
from pathlib import Path

DATA_EXT = {".csv", ".tsv", ".xlsx", ".xls", ".json", ".jsonl", ".parquet", ".feather"}
TEXT_EXT = {".py", ".md", ".sql", ".txt", ".yaml", ".yml", ".toml", ".cfg", ".ini"}
RAW_EXT = {".log", ".pcap", ".pcapng"}  # uploaded raw data the candidate parses (.txt stays as notes)
SKIP_DIRS = {"__pycache__", ".ipynb_checkpoints", ".verify", ".git", ".venv"}
MAX_TEXT = 200_000


def _visible(rel: Path) -> bool:
    return not any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts) and not rel.name.startswith("_")


def scan(workdir: Path) -> list[dict]:
    """Every file in the folder: {path, size, kind}. kind is text (editable), data (preview) or other."""
    out = []
    for f in sorted(workdir.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(workdir)
        if not _visible(rel):
            continue
        size = f.stat().st_size
        suf = f.suffix.lower()
        kind = "text" if suf in TEXT_EXT and size <= MAX_TEXT else "data" if suf in DATA_EXT else "other"
        out.append({"path": rel.as_posix(), "size": size, "kind": kind})
    return out


def text_files(workdir: Path) -> dict[str, str]:
    files = {}
    for item in scan(workdir):
        if item["kind"] == "text":
            try:
                files[item["path"]] = (workdir / item["path"]).read_text()
            except UnicodeDecodeError:
                pass
    return files


def safe_path(workdir: Path, rel: str) -> Path | None:
    rel = (rel or "").strip().lstrip("/")
    if not rel or ".." in Path(rel).parts:
        return None
    p = (workdir / rel).resolve()
    return p if p.is_relative_to(workdir.resolve()) else None


def _read_table(p: Path, nrows: int | None = None):
    import pandas as pd

    suf = p.suffix.lower()
    if suf in (".csv", ".tsv"):
        return pd.read_csv(p, sep="\t" if suf == ".tsv" else ",", nrows=nrows, low_memory=False)
    if suf in (".xlsx", ".xls"):
        return pd.read_excel(p, nrows=nrows)
    if suf == ".jsonl":
        return pd.read_json(p, lines=True, nrows=nrows)
    if suf == ".json":
        return pd.read_json(p)
    if suf == ".parquet":
        return pd.read_parquet(p)
    if suf == ".feather":
        return pd.read_feather(p)
    raise ValueError("not a table")


def count_rows(p: Path) -> int | None:
    if p.suffix.lower() in (".csv", ".tsv"):
        with p.open("rb") as fh:
            return max(0, sum(1 for _ in fh) - 1)
    try:
        return len(_read_table(p))
    except Exception:
        return None


def preview(workdir: Path, rel: str, rows: int = 100) -> dict:
    """What the file viewer shows for a data file: first rows, columns and types, row count."""
    p = safe_path(workdir, rel)
    if not p or not p.is_file():
        return {"error": "file not found"}
    if p.suffix.lower() in DATA_EXT:
        try:
            df = _read_table(p, nrows=rows)
            return {
                "kind": "table",
                "rows": count_rows(p),
                "columns": [{"name": str(c), "dtype": str(t)} for c, t in df.dtypes.items()],
                "html": df.head(rows).to_html(classes="df", border=0, max_cols=60),
            }
        except Exception as e:
            pass  # fall through to raw text
    try:
        with p.open("r", errors="replace") as fh:
            text = fh.read(20_000)
        return {"kind": "text", "text": text}
    except Exception as e:
        return {"error": str(e)}


def describe_table(p: Path) -> str:
    """One line for the problem writer: rows and columns of an uploaded dataset."""
    try:
        df = _read_table(p, nrows=2000)
        cols = ", ".join(f"{c} ({t})" for c, t in list(df.dtypes.items())[:60])
        return f"{count_rows(p)} rows; columns: {cols}"
    except Exception as e:
        return f"couldn't read as a table ({e})"


def copy_data(src_dir: Path, workdir: Path) -> list[str]:
    """Copies data files (CSV, Excel, JSON, Parquet, raw logs and captures) from src_dir into workdir/data/."""
    if not src_dir.exists():
        return []
    copied = []
    for f in sorted(src_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in DATA_EXT | RAW_EXT:
            (workdir / "data").mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, workdir / "data" / f.name)
            copied.append(f"data/{f.name}")
    return copied


def write_files(workdir: Path, files: dict[str, str]):
    for rel, content in files.items():
        p = safe_path(workdir, rel)
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
