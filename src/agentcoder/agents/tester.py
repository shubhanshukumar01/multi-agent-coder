"""Tester: checks syntax, installs dependencies in an isolated venv, runs pytest, reports failures."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from ..state import TestFailure, TestReport
from .base import AgentContext, AgentResult, BaseAgent, register_agent
from .coder import parse_file_blocks

MAX_FEEDBACK_CHARS = 7000


def _tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "…" + text[-limit:]


def _run(cmd: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        result = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, stdin=subprocess.DEVNULL,
        )
        return result.returncode, (result.stdout or "") + (result.stderr or "")
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        return -9, f"{output}\nTimed out after {timeout}s"
    except OSError as exc:
        return -1, str(exc)


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def parse_junit(path: Path) -> tuple[dict[str, int | float], list[TestFailure]]:
    totals: dict[str, int | float] = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "time": 0.0}
    failures: list[TestFailure] = []
    if not path.exists():
        return totals, failures
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    for suite in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            totals[key] = int(totals[key]) + int(suite.get(key, 0) or 0)
        totals["time"] = float(totals["time"]) + float(suite.get("time", 0) or 0)
    for case in root.iter("testcase"):
        for kind in ("failure", "error"):
            element = case.find(kind)
            if element is None:
                continue
            classname = (case.get("classname") or "").replace(".", "/")
            name = f"{classname}::{case.get('name')}" if classname else str(case.get("name"))
            failures.append(TestFailure(
                test=name, kind=kind, message=(element.get("message") or "")[:500],
                details=_tail(element.text or "", 3000),
            ))
    return totals, failures


@register_agent
class TesterAgent(BaseAgent):
    name = "tester"
    title = "Tester"
    description = "Runs the test suite in an isolated environment and reports failures to the Coder."
    icon = "flask"
    color = "green"

    async def run(self, ctx: AgentContext, task=None) -> AgentResult:
        settings = ctx.settings.testing
        if not settings.enabled:
            ctx.set_agent(self.name, "skipped", "Testing disabled")
            return AgentResult(status="skipped", summary="Testing disabled")
        ctx.set_agent(self.name, "running", "Checking syntax")
        report = TestReport(iteration=ctx.state.iteration)
        root = ctx.workspace.root
        files = ctx.workspace.list_files()

        syntax_failures = self._syntax_check(ctx, files)
        if syntax_failures:
            report.ran = True
            report.errors = len(syntax_failures)
            report.failures = syntax_failures
            report.note = "Syntax errors; tests not run"
            return self._finish(ctx, report)

        if not any(is_test_file(f) for f in files) and settings.generate_tests_if_missing:
            await self._generate_tests(ctx)
            files = ctx.workspace.list_files()
        if not any(is_test_file(f) for f in files):
            report.note = "No tests found"
            report.success = True
            ctx.log(self.name, "No tests to run", level="warn")
            return self._finish(ctx, report)

        python, install_error = await self._prepare_environment(ctx)
        if install_error:
            report.ran = True
            report.errors = 1
            report.note = "Dependency installation failed"
            report.output = install_error
            report.failures = [TestFailure(test="requirements.txt", kind="error",
                                           message="pip could not install the requirements",
                                           details=_tail(install_error, 3000))]
            return self._finish(ctx, report)

        ctx.set_agent(self.name, "running", "Running pytest")
        ctx.log(self.name, "Running the test suite")
        junit = root / ".agentcoder" / "junit.xml"
        junit.parent.mkdir(parents=True, exist_ok=True)
        junit.unlink(missing_ok=True)
        cmd = [python, "-m", "pytest", *settings.pytest_args, f"--junitxml={junit}", "--rootdir", str(root),
               *self._config_args(root)]
        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        env["PYTHONPATH"] = os.pathsep.join([str(root), str(root / "src")])
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        started = time.monotonic()
        code, output = await asyncio.to_thread(_run, cmd, root, settings.timeout_seconds, env)
        report.duration = round(time.monotonic() - started, 2)
        report.ran = True
        report.command = "pytest " + " ".join(settings.pytest_args)
        report.output = _tail(output, 12000)
        totals, failures = parse_junit(junit) if junit.exists() else ({}, [])
        report.failed = int(totals.get("failures", 0))
        report.errors = int(totals.get("errors", 0))
        report.skipped = int(totals.get("skipped", 0))
        report.passed = max(0, int(totals.get("tests", 0)) - report.failed - report.errors - report.skipped)
        report.failures = failures
        if code == -9:
            report.note = f"Timed out after {settings.timeout_seconds}s (infinite loop or waiting for input?)"
            report.errors = max(report.errors, 1)
        elif code == 5:
            report.note = "No tests were collected"
        elif code not in (0, 1) and not failures:
            report.errors = max(report.errors, 1)
            report.note = f"pytest exited with code {code}"
            report.failures = [TestFailure(test="pytest", kind="error", message=report.note, details=_tail(output, 3000))]
        return self._finish(ctx, report, exit_code=code)

    # ------------------------------------------------------------------ steps
    def _syntax_check(self, ctx: AgentContext, files: list[str]) -> list[TestFailure]:
        failures = []
        for rel in files:
            if not rel.endswith(".py"):
                continue
            try:
                compile(ctx.workspace.read(rel) or "", rel, "exec")
            except SyntaxError as exc:
                failures.append(TestFailure(
                    test=f"{rel}:{exc.lineno}", kind="error", message=f"SyntaxError: {exc.msg}",
                    details=(exc.text or "").rstrip(),
                ))
        return failures

    @staticmethod
    def _config_args(root: Path) -> list[str]:
        """Use the project's own pytest config if it has one; otherwise isolate from parent folders."""
        if (root / "pytest.ini").exists():
            return ["-c", str(root / "pytest.ini")]
        pyproject = root / "pyproject.toml"
        if pyproject.exists() and "[tool.pytest" in pyproject.read_text(encoding="utf-8", errors="ignore"):
            return ["-c", str(pyproject)]
        ini = root / ".agentcoder" / "pytest.ini"
        ini.parent.mkdir(parents=True, exist_ok=True)
        ini.write_text("[pytest]\n", encoding="utf-8")
        return ["-c", str(ini), "--confcutdir", str(root)]

    async def _prepare_environment(self, ctx: AgentContext) -> tuple[str, str | None]:
        settings = ctx.settings.testing
        root = ctx.workspace.root
        if settings.isolation == "current":
            return sys.executable, None
        venv = root / ".venv"
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.exists():
            ctx.set_agent(self.name, "running", "Creating an isolated virtual environment")
            ctx.log(self.name, "Creating an isolated virtual environment for the tests")
            code, output = await asyncio.to_thread(_run, [sys.executable, "-m", "venv", str(venv)], root, 300)
            if code != 0 or not python.exists():
                return sys.executable, f"Could not create a virtual environment:\n{output}"
        requirements = root / "requirements.txt"
        wanted = ["pytest"]
        req_text = requirements.read_text(encoding="utf-8", errors="ignore") if requirements.exists() else ""
        fingerprint = hashlib.sha256(("pytest\n" + (req_text if settings.install_requirements else "")).encode()).hexdigest()
        marker = root / ".agentcoder" / "installed.sha256"
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == fingerprint:
            return str(python), None
        cmd = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-q", *wanted]
        if settings.install_requirements and req_text.strip():
            cmd += ["-r", str(requirements)]
            ctx.log(self.name, "Installing the project's requirements")
        ctx.set_agent(self.name, "running", "Installing dependencies")
        code, output = await asyncio.to_thread(_run, cmd, root, settings.install_timeout_seconds)
        if code != 0:
            return str(python), output
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(fingerprint, encoding="utf-8")
        return str(python), None

    async def _generate_tests(self, ctx: AgentContext) -> None:
        ctx.set_agent(self.name, "running", "Writing tests")
        ctx.log(self.name, "The project has no tests, so I'm writing some")
        plan = ctx.state.plan
        lines = [
            f"PACKAGE: {plan.package_name if plan else ''}",
            "REQUIREMENTS:", *[f"- {r}" for r in (ctx.state.requirements.functional if ctx.state.requirements else [])],
            "REPOSITORY MAP:", ctx.workspace.repo_map(ctx.settings.context.repo_map_chars),
        ]
        budget = ctx.settings.context.max_context_chars
        for rel in ctx.workspace.list_files():
            if rel.endswith(".py") and not rel.startswith("tests/") and rel != "app.py":
                content = ctx.workspace.read(rel, max_chars=ctx.settings.context.max_file_chars) or ""
                if len(content) > budget:
                    break
                budget -= len(content)
                lines.append(f'<current_file path="{rel}">\n{content}</current_file>')
        text = await ctx.chat(self.name, "tester.generate", ctx.prompt("tester"), "\n".join(lines))
        ops, _note = parse_file_blocks(text)
        for op in ops:
            path = ctx.workspace.normalize(op.path)
            if op.content and (path.startswith("tests/") or path == "conftest.py"):
                ctx.write_file(path, op.content, agent=self.name)

    def _finish(self, ctx: AgentContext, report: TestReport, exit_code: int | None = None) -> AgentResult:
        problems = report.failed + report.errors
        report.success = report.success or (report.ran and problems == 0 and exit_code in (0, None, 5))
        ctx.state.test_reports.append(report)
        ctx.save("test_reports")
        if report.success:
            message = f"All {report.passed} tests passed" if report.passed else (report.note or "No failures")
            ctx.log(self.name, message, level="success")
            ctx.set_agent(self.name, "done", message)
            return AgentResult(summary=message)
        message = f"{report.failed} failed, {report.errors} errors, {report.passed} passed"
        if report.note:
            message += f" ({report.note})"
        ctx.log(self.name, f"Tests failing: {message}", level="error")
        ctx.set_agent(self.name, "error", message)
        return AgentResult(status="blocked", summary=message, feedback=[self._feedback(report)])

    @staticmethod
    def _feedback(report: TestReport) -> str:
        parts = [f"AUTOMATED TESTS FAILED ({report.failed} failed, {report.errors} errors, {report.passed} passed)."]
        if report.note:
            parts.append(f"Note: {report.note}")
        for index, failure in enumerate(report.failures[:8], start=1):
            parts.append(f"{index}. {failure.test} [{failure.kind}]: {failure.message}\n{_tail(failure.details, 1500)}")
        if not report.failures and report.output:
            parts.append(_tail(report.output, 3000))
        text = "\n".join(parts)
        return text if len(text) <= MAX_FEEDBACK_CHARS else text[:MAX_FEEDBACK_CHARS] + "\n…"
