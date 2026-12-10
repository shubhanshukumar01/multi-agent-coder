"""Offline demo provider.

Scripted, deterministic responses for every agent so the whole pipeline (questions, plan,
code, a failing test, a fix round, review, approval) can be demonstrated and tested without
any model. The generated tool is real, runnable Python.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from .base import LLMProvider, LLMResponse


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "process_tool"
    return ("tool_" + slug) if slug[0].isdigit() else slug[:40].rstrip("_")


def _field(prompt: str, name: str, default: str = "") -> str:
    match = re.search(rf"^{name}:\s*(.+)$", prompt, re.M)
    return match.group(1).strip() if match else default


def _files(files: dict[str, str]) -> str:
    return "\n".join(f'<file path="{path}">\n{content.strip()}\n</file>\n' for path, content in files.items())


CORE = '''
"""Core business logic for __TITLE__.

Loads tabular records, totals a numeric field per category and exports the summary.
Everything here is a pure function, so it is easy to test and reuse from any interface.
"""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path


class DataError(ValueError):
    """Raised when the input data is missing or malformed."""


def load_records_from_text(text: str) -> list[dict[str, str]]:
    """Parse CSV text (with a header row) into row dictionaries."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise DataError("The CSV data has no header row.")
    return [dict(row) for row in reader]


def load_records(path: str | Path) -> list[dict[str, str]]:
    """Read a CSV file into row dictionaries."""
    path = Path(path)
    if not path.exists():
        raise DataError(f"Input file not found: {path}")
    return load_records_from_text(path.read_text(encoding="utf-8-sig"))


def summarize(records: list[dict[str, str]], group_by: str, value_field: str) -> list[dict[str, object]]:
    """Total ``value_field`` per distinct ``group_by`` value, largest total first."""
    totals: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for line_number, row in enumerate(records, start=2):
        if group_by not in row or value_field not in row:
            raise DataError(f"Missing column '{group_by}' or '{value_field}'.")
        key = (row[group_by] or "").strip() or "(blank)"
        raw = str(row[value_field] or "").replace(",", "").strip()
        try:
            amount = float(raw)
        except ValueError as exc:
            raise DataError(f"Row {line_number}: '{row[value_field]}' is not a number.") from exc
        totals[key] += amount
        counts[key] += 1
    rows = [
        {"group": key, "count": __COUNT__, "total": round(total, 2)}
        for key, total in totals.items()
    ]
    return sorted(rows, key=lambda row: row["total"], reverse=True)


def to_csv_text(rows: list[dict[str, object]]) -> str:
    """Render summary rows as CSV text."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["group", "count", "total"], lineterminator="\\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def export(rows: list[dict[str, object]], path: str | Path, fmt: str = "csv") -> Path:
    """Write summary rows to ``path`` as CSV or JSON."""
    path = Path(path)
    if fmt == "json":
        path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    elif fmt == "csv":
        path.write_text(to_csv_text(rows), encoding="utf-8")
    else:
        raise DataError(f"Unsupported format '{fmt}'. Use csv or json.")
    return path
'''

CLI = '''
"""Command-line interface.

Usage:
    python -m __PKG__ data.csv --group-by region --value amount --output summary.csv
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .core import DataError, export, load_records, summarize


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="__PKG__", description="__TITLE__")
    parser.add_argument("input", help="CSV file to summarize")
    parser.add_argument("--group-by", required=True, help="column to group by")
    parser.add_argument("--value", required=True, help="numeric column to total")
    parser.add_argument("--output", help="optional file to save the summary to")
    parser.add_argument("--format", choices=["csv", "json"], default="csv", help="output format")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rows = summarize(load_records(args.input), args.group_by, args.value)
    except DataError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"{'Group':<28}{'Count':>8}{'Total':>16}")
    for row in rows:
        print(f"{row['group']:<28}{row['count']:>8}{row['total']:>16,.2f}")
    if args.output:
        export(rows, args.output, args.format)
        print(f"Saved {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

TESTS = '''
from pathlib import Path

import pytest

from __PKG__.cli import main
from __PKG__.core import DataError, export, load_records, load_records_from_text, summarize, to_csv_text

SAMPLE = "region,amount\\nNorth,10\\nSouth,5\\nNorth,2.5\\n"


@pytest.fixture
def csv_file(tmp_path: Path) -> Path:
    path = tmp_path / "data.csv"
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def test_load_records(csv_file: Path) -> None:
    records = load_records(csv_file)
    assert len(records) == 3
    assert records[0] == {"region": "North", "amount": "10"}


def test_summarize_totals_and_order(csv_file: Path) -> None:
    rows = summarize(load_records(csv_file), "region", "amount")
    assert rows[0] == {"group": "North", "count": 2, "total": 12.5}
    assert rows[1]["group"] == "South"


def test_summarize_counts_per_group() -> None:
    rows = summarize(load_records_from_text(SAMPLE), "region", "amount")
    assert {row["group"]: row["count"] for row in rows} == {"North": 2, "South": 1}


def test_bad_number_raises() -> None:
    with pytest.raises(DataError):
        summarize([{"region": "A", "amount": "abc"}], "region", "amount")


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DataError):
        load_records(tmp_path / "missing.csv")


def test_export_formats(tmp_path: Path) -> None:
    rows = [{"group": "A", "count": 1, "total": 2.0}]
    assert export(rows, tmp_path / "out.json", "json").read_text(encoding="utf-8").startswith("[")
    assert to_csv_text(rows).startswith("group,count,total")


def test_cli(csv_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(csv_file), "--group-by", "region", "--value", "amount"]) == 0
    assert "North" in capsys.readouterr().out
'''

APP = '''
"""Streamlit interface. Run with:  streamlit run app.py"""

from __future__ import annotations

import streamlit as st

from __PKG__.core import DataError, load_records_from_text, summarize, to_csv_text

st.set_page_config(page_title="__TITLE__", layout="wide")
st.title("__TITLE__")
st.caption("Upload a CSV, choose how to group it, and download the summary.")

uploaded = st.file_uploader("CSV file", type=["csv"])
if uploaded is None:
    st.info("Upload a CSV file to get started.")
    st.stop()

try:
    records = load_records_from_text(uploaded.getvalue().decode("utf-8-sig"))
except DataError as exc:
    st.error(str(exc))
    st.stop()

columns = list(records[0].keys()) if records else []
with st.sidebar:
    st.header("Options")
    group_by = st.selectbox("Group by", columns)
    value_field = st.selectbox("Value to total", columns, index=min(1, len(columns) - 1))

if st.button("Summarize", type="primary"):
    try:
        rows = summarize(records, group_by, value_field)
    except DataError as exc:
        st.error(str(exc))
    else:
        left, right = st.columns(2)
        left.metric("Groups", len(rows))
        right.metric("Grand total", f"{sum(row['total'] for row in rows):,.2f}")
        st.dataframe(rows, use_container_width=True)
        st.download_button("Download CSV", to_csv_text(rows), file_name="summary.csv", mime="text/csv")
'''

README = '''
# __TITLE__

Summarizes tabular data: totals a numeric column per category and exports the result.
Generated by Multi-Agent Coder.

## Setup

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt   # Windows: .venv\\Scripts\\pip install -r requirements.txt
```

## Usage

```bash
python -m __PKG__ data.csv --group-by region --value amount --output summary.csv
```
__UI_USAGE__
## Tests

```bash
pip install pytest && pytest -q
```
'''


class MockProvider(LLMProvider):
    type_name = "mock"
    needs_api_key = False
    max_retries = 0

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        prompt = "\n".join(message.content for message in messages)
        text = self.respond(purpose, prompt)
        if on_token:
            delay = float(self.settings.options.get("delay", 0) or 0)
            for start in range(0, len(text), 24):
                on_token(text[start : start + 24])
                if delay:
                    await asyncio.sleep(delay)
        return LLMResponse(text, model or "demo", max(1, len(prompt) // 4), max(1, len(text) // 4))

    async def list_models(self) -> list[dict[str, Any]]:
        return [{"id": "demo"}]

    # ------------------------------------------------------------------ scripted agents
    def respond(self, purpose: str, prompt: str) -> str:
        handler = {
            "supervisor.analyze": self._analyze,
            "supervisor.plan": self._plan,
            "supervisor.summary": self._summary,
            "code_search.select": lambda p: json.dumps({"files": []}),
            "coder.implement": self._implement,
            "coder.fix": self._fix,
            "tester.generate": lambda p: _files({"tests/test_core.py": self._render(TESTS, p)}),
            "reviewer.review": self._review,
        }.get(purpose)
        return handler(prompt) if handler else "OK"

    def _context(self, prompt: str) -> dict[str, str]:
        title = _field(prompt, "PROJECT", "Process Automation Tool")
        return {"title": title, "pkg": _field(prompt, "PACKAGE", _slug(title)), "ui": _field(prompt, "UI", "none")}

    def _render(self, template: str, prompt: str, *, fixed: bool = True) -> str:
        ctx = self._context(prompt)
        ui_usage = "\n## User interface\n\n```bash\nstreamlit run app.py\n```\n" if ctx["ui"] != "none" else ""
        return (
            template.replace("__TITLE__", ctx["title"])
            .replace("__PKG__", ctx["pkg"])
            .replace("__COUNT__", "counts[key]" if fixed else "len(records)")
            .replace("__UI_USAGE__", ui_usage)
        )

    def _analyze(self, prompt: str) -> str:
        brd = prompt.split("<brd>", 1)[-1].split("</brd>", 1)[0]
        heading = next((line.lstrip("#").strip() for line in brd.splitlines() if line.startswith("#")), "")
        hint = _field(prompt, "PROJECT_NAME_HINT")
        title = hint if hint and hint != "(none)" else (heading or "Process Automation Tool")
        bullets = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", line).strip() for line in brd.splitlines()]
        requirements = [b for b, line in zip(bullets, brd.splitlines(), strict=True) if re.match(r"^\s*(?:[-*]|\d+[.)])\s+", line)]
        questions = []
        if "TBD" in brd:
            questions.append({
                "id": "q1",
                "question": "The BRD marks the export format as TBD. Which format should the summary be saved in?",
                "why": "It decides which exporter the Coder builds and tests.",
                "options": ["CSV", "JSON", "Both CSV and JSON"],
            })
        return json.dumps({
            "project_name": title,
            "summary": f"{title}: a small tool that loads the team's tabular data, totals values per category "
                       "and exports a summary, replacing a manual spreadsheet process.",
            "functional_requirements": requirements[:8] or ["Load a CSV file", "Total a value column per category", "Export the summary"],
            "non_functional_requirements": ["Runs locally with Python 3.10+", "Clear error messages for bad input"],
            "inputs": ["CSV file with a header row"],
            "outputs": ["Summary table (CSV or JSON)"],
            "assumptions": ["Input files are UTF-8 encoded", "Numbers may contain thousands separators"],
            "questions": questions,
        }, indent=2)

    def _plan(self, prompt: str) -> str:
        ctx = self._context(prompt)
        pkg = ctx["pkg"]
        tasks = [
            {"id": "T1", "title": "Core processing logic",
             "description": "Load CSV data, total a numeric column per category, export CSV/JSON.",
             "files": [f"{pkg}/__init__.py", f"{pkg}/core.py", "requirements.txt", "conftest.py"],
             "acceptance": ["summarize() returns totals and counts per group, largest first", "Bad numbers raise DataError"]},
            {"id": "T2", "title": "Command-line interface",
             "description": "argparse CLI wrapping the core functions, plus README.",
             "files": [f"{pkg}/cli.py", f"{pkg}/__main__.py", "README.md"],
             "acceptance": ["python -m package input.csv --group-by X --value Y prints a table"]},
            {"id": "T3", "title": "Automated tests",
             "description": "pytest suite for the core logic and CLI.",
             "files": ["tests/test_core.py"],
             "acceptance": ["Tests cover totals, counts, errors and exports"]},
        ]
        if ctx["ui"] != "none":
            tasks.append({"id": "T4", "title": "Streamlit user interface",
                          "description": "Upload a CSV, pick columns, view and download the summary.",
                          "files": ["app.py", "requirements.txt"],
                          "acceptance": ["streamlit run app.py shows the upload form"]})
        return json.dumps({
            "package_name": pkg,
            "architecture": f"{pkg}.core holds pure business logic; {pkg}.cli and app.py are thin interfaces over it.",
            "tasks": tasks,
            "test_strategy": "Unit-test core functions with small in-memory CSVs; smoke-test the CLI.",
            "run_instructions": f"python -m {pkg} data.csv --group-by region --value amount",
        }, indent=2)

    def _implement(self, prompt: str) -> str:
        ctx = self._context(prompt)
        task = _field(prompt, "TASK_ID", "T1")
        title = ctx["title"]
        if task == "T1":
            files = {
                f"{ctx['pkg']}/__init__.py": f'"""{title}."""\n\n__version__ = "0.1.0"\n',
                f"{ctx['pkg']}/core.py": self._render(CORE, prompt, fixed=False),
                "requirements.txt": "# Standard library only for the core; UI dependencies are added below.\n"
                + ("streamlit>=1.30\n" if ctx["ui"] != "none" else ""),
                "conftest.py": '"""Makes the project root importable when running pytest."""\n',
            }
            note = "Implemented the core loader, summarizer and exporters."
        elif task == "T2":
            files = {
                f"{ctx['pkg']}/cli.py": self._render(CLI, prompt),
                f"{ctx['pkg']}/__main__.py": "from .cli import main\n\nraise SystemExit(main())\n",
                "README.md": self._render(README, prompt),
            }
            note = "Added the command-line interface and README."
        elif task == "T3":
            files = {"tests/test_core.py": self._render(TESTS, prompt)}
            note = "Wrote pytest tests for the core logic and CLI."
        else:
            files = {"app.py": self._render(APP, prompt)}
            note = "Built a clean Streamlit interface over the core functions."
        return note + "\n\n" + _files(files)

    def _fix(self, prompt: str) -> str:
        files = {f"{self._context(prompt)['pkg']}/core.py": self._render(CORE, prompt)}
        note = "Fixed summarize(): counts are now tracked per group instead of using the total row count."
        if "Human reviewer" in prompt:
            readme = self._render(README, prompt) + "\n## Changelog\n\n- Applied reviewer feedback.\n"
            files["README.md"] = readme
            note += " Applied the reviewer's feedback."
        return note + "\n\n" + _files(files)

    def _review(self, prompt: str) -> str:
        pkg = self._context(prompt)["pkg"]
        return json.dumps({
            "verdict": "approve",
            "summary": "Clean structure: business logic is isolated in core.py and covered by tests. No security issues found.",
            "findings": [{
                "severity": "minor", "category": "style", "file": f"{pkg}/core.py", "line": 1,
                "message": "Consider logging skipped or malformed rows for auditability.",
                "suggestion": "Add an optional logger parameter to summarize().",
            }],
        }, indent=2)

    def _summary(self, prompt: str) -> str:
        ctx = self._context(prompt)
        ui = "\n- **Web UI:** `streamlit run app.py`" if ctx["ui"] != "none" else ""
        return (
            f"## {ctx['title']} is ready\n\n"
            "The team built a small, tested Python tool that loads your CSV data, totals a value per "
            "category and exports the summary.\n\n"
            "### How to run\n\n"
            f"- **Install:** `pip install -r requirements.txt`\n"
            f"- **Command line:** `python -m {ctx['pkg']} data.csv --group-by region --value amount`{ui}\n"
            "- **Tests:** `pytest -q`\n\n"
            "### Notes\n\n"
            "- Tests caught a counting bug in the first version; the Coder fixed it in one round.\n"
            "- Assumes UTF-8 CSV files with a header row.\n"
        )
