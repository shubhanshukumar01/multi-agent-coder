"""The agents' sandboxed project folder.

Each run gets its own git repository. Agents commit to the ``agents/work`` branch; only a
human approval merges that branch into ``main`` (the "human approval before merging" rule).
All paths are validated so agents can never write outside the workspace or into ``.git``.
"""

from __future__ import annotations

import ast
import difflib
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

IGNORED_DIRS = {
    ".git", ".venv", "venv", "env", "__pycache__", ".pytest_cache", ".agentcoder", "node_modules",
    ".mypy_cache", ".ruff_cache", ".idea", ".vscode", "dist", "build", ".tox", ".eggs",
}
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".csv", ".html",
    ".css", ".js", ".ts", ".sql", ".sh", ".bat", ".ps1", ".rst", ".env", ".example", ".j2", ".jinja",
}
GIT_EXCLUDES = [".venv/", "venv/", "__pycache__/", "*.pyc", ".pytest_cache/", ".agentcoder/", ".ruff_cache/"]
MAX_DIFF_CHARS = 30000


class WorkspaceError(RuntimeError):
    pass


def rmtree(path: Path) -> None:
    """``shutil.rmtree`` that also removes read-only files (git objects on Windows)."""

    def _retry(func: Any, target: str, _exc: Any) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:  # pragma: no cover - depends on interpreter
        shutil.rmtree(path, onerror=_retry)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        args = ast.unparse(node.args)
    except Exception:  # pragma: no cover - defensive
        args = "..."
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix} {node.name}({args}){returns}"


class Workspace:
    WORK_BRANCH = "agents/work"
    MAIN_BRANCH = "main"

    def __init__(self, root: Path, use_git: bool = True) -> None:
        self.root = Path(root).resolve()
        self.git_enabled = use_git and shutil.which("git") is not None

    # ------------------------------------------------------------------ git
    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if check and result.returncode != 0:
            raise WorkspaceError(f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
        return result

    def init(self, seed_path: str | None = None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if seed_path:
            seed = Path(seed_path).expanduser().resolve()
            if not seed.is_dir():
                raise WorkspaceError(f"Existing project folder not found: {seed}")
            shutil.copytree(seed, self.root, ignore=shutil.ignore_patterns(*IGNORED_DIRS), dirs_exist_ok=True)
        if not self.git_enabled:
            return
        if not (self.root / ".git").exists():
            self._git("init")
            self._git("symbolic-ref", "HEAD", f"refs/heads/{self.MAIN_BRANCH}")
            for key, value in (
                ("user.name", "Multi-Agent Coder"),
                ("user.email", "agents@agentcoder.local"),
                ("core.autocrlf", "false"),
                ("commit.gpgsign", "false"),
            ):
                self._git("config", key, value)
            exclude = self.root / ".git" / "info" / "exclude"
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text("\n".join(GIT_EXCLUDES) + "\n", encoding="utf-8")
            self._git("add", "-A")
            message = "Seed existing project" if seed_path else "Initialize workspace"
            self._git("commit", "--allow-empty", "-m", message)
        self._git("checkout", "-B", self.WORK_BRANCH)

    def commit(self, message: str) -> str | None:
        if not self.git_enabled:
            return None
        self._git("add", "-A")
        if self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return None
        self._git("commit", "-m", message)
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def merge_to_main(self, message: str) -> bool:
        if not self.git_enabled:
            return False
        self.commit("Final changes before merge")
        self._git("checkout", self.MAIN_BRANCH)
        self._git("merge", "--no-ff", self.WORK_BRANCH, "-m", message)
        return True

    def diff_stats(self) -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        if self.git_enabled and (self.root / ".git").exists():
            self.commit("Snapshot for review")
            result = self._git("diff", "--numstat", self.MAIN_BRANCH, self.WORK_BRANCH, check=False)
            for line in result.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) == 3:
                    added, removed, path = parts
                    files.append({
                        "path": path,
                        "additions": int(added) if added.isdigit() else 0,
                        "deletions": int(removed) if removed.isdigit() else 0,
                    })
        return {
            "files": len(files),
            "additions": sum(f["additions"] for f in files),
            "deletions": sum(f["deletions"] for f in files),
            "list": files,
        }

    def log(self, limit: int = 30) -> list[dict[str, str]]:
        if not self.git_enabled or not (self.root / ".git").exists():
            return []
        result = self._git("log", "--all", "--topo-order", f"-{limit}", "--pretty=format:%h\t%s\t%cI", check=False)
        entries = []
        for line in result.stdout.splitlines():
            sha, _, rest = line.partition("\t")
            subject, _, date = rest.partition("\t")
            entries.append({"sha": sha, "subject": subject, "date": date})
        return entries

    # ------------------------------------------------------------------ paths & files
    def normalize(self, rel: str) -> str:
        rel = (rel or "").strip().strip("`'\"").replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        return rel

    def safe_path(self, rel: str) -> Path:
        rel = self.normalize(rel)
        if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise WorkspaceError(f"Refusing path outside the workspace: {rel!r}")
        parts = Path(rel).parts
        if ".git" in parts or ".." in parts:
            raise WorkspaceError(f"Refusing unsafe path: {rel!r}")
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise WorkspaceError(f"Refusing path outside the workspace: {rel!r}")
        return target

    def exists(self, rel: str) -> bool:
        try:
            return self.safe_path(rel).is_file()
        except WorkspaceError:
            return False

    def read(self, rel: str, max_chars: int | None = None) -> str | None:
        try:
            path = self.safe_path(rel)
        except WorkspaceError:
            return None
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        if max_chars and len(text) > max_chars:
            text = text[:max_chars] + f"\n... [truncated, {len(text) - max_chars} more characters]"
        return text

    def write(self, rel: str, content: str) -> dict[str, Any] | None:
        """Write a file and return a change record, or ``None`` if nothing changed."""
        path = self.safe_path(rel)
        rel = path.relative_to(self.root).as_posix()
        if content and not content.endswith("\n"):
            content += "\n"
        old = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        if old == content:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return self._change(rel, old, content)

    def delete(self, rel: str) -> dict[str, Any] | None:
        path = self.safe_path(rel)
        if not path.is_file():
            return None
        rel = path.relative_to(self.root).as_posix()
        old = path.read_text(encoding="utf-8", errors="replace")
        path.unlink()
        return self._change(rel, old, None)

    @staticmethod
    def _change(rel: str, old: str | None, new: str | None) -> dict[str, Any]:
        diff_lines = list(
            difflib.unified_diff(
                (old or "").splitlines(keepends=True),
                (new or "").splitlines(keepends=True),
                fromfile=f"a/{rel}" if old is not None else "/dev/null",
                tofile=f"b/{rel}" if new is not None else "/dev/null",
                n=3,
            )
        )
        additions = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
        deletions = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))
        diff = "".join(line if line.endswith("\n") else line + "\n" for line in diff_lines)
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS] + "\n... [diff truncated]\n"
        action = "created" if old is None else ("deleted" if new is None else "modified")
        return {"path": rel, "action": action, "additions": additions, "deletions": deletions, "diff": diff}

    def list_files(self) -> list[str]:
        if not self.root.exists():
            return []
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS and not d.endswith(".egg-info"))
            for name in sorted(filenames):
                if name.endswith((".pyc", ".pyo")):
                    continue
                found.append((Path(dirpath) / name).relative_to(self.root).as_posix())
        return sorted(found)

    def file_infos(self) -> list[dict[str, Any]]:
        return [{"path": rel, "size": (self.root / rel).stat().st_size} for rel in self.list_files()]

    # ------------------------------------------------------------------ search & maps
    def search(self, terms: list[str], limit: int = 20) -> list[tuple[str, float]]:
        terms = list(dict.fromkeys(t.lower() for t in terms if len(t) >= 3))
        if not terms:
            return []
        results: list[tuple[str, float]] = []
        for rel in self.list_files():
            path = self.root / rel
            score = 0.0
            lowered_path = rel.lower()
            score += sum(3.0 for term in terms if term in lowered_path)
            if path.suffix.lower() in TEXT_SUFFIXES and path.stat().st_size < 400_000:
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                for term in terms:
                    count = text.count(term)
                    if count:
                        score += 1.0 + math.log(count)
            if score > 0:
                results.append((rel, round(score, 2)))
        results.sort(key=lambda item: (-item[1], item[0]))
        return results[:limit]

    def outline(self, rel: str) -> list[str]:
        """Top-level classes and function signatures of a Python file."""
        text = self.read(rel) or ""
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            return [f"!! syntax error on line {exc.lineno}: {exc.msg}"]
        lines: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lines.append(_signature(node))
            elif isinstance(node, ast.ClassDef):
                lines.append(f"class {node.name}")
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                        not sub.name.startswith("_") or sub.name == "__init__"
                    ):
                        lines.append("    " + _signature(sub))
        return lines

    def repo_map(self, max_chars: int = 8000) -> str:
        lines: list[str] = []
        for rel in self.list_files():
            size = (self.root / rel).stat().st_size
            lines.append(f"{rel}  ({size} bytes)")
            if rel.endswith(".py") and size < 200_000:
                lines.extend("    " + entry for entry in self.outline(rel))
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n... (repository map truncated)"
        return text or "(empty project: no files yet)"

    # ------------------------------------------------------------------ delivery
    def export(self, destination: Path) -> Path:
        destination = Path(destination).resolve()
        if destination.exists():
            rmtree(destination)
        ignore = shutil.ignore_patterns(*(IGNORED_DIRS - {".git"}), "*.pyc")
        shutil.copytree(self.root, destination, ignore=ignore)
        return destination

    def zip(self, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel in self.list_files():
                archive.write(self.root / rel, rel)
        return destination
