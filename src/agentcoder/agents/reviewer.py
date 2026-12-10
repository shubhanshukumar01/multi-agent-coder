"""Reviewer: static security checks, ruff, and an LLM code review for bugs, security and style."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..state import ReviewFinding, ReviewReport
from .base import AgentContext, AgentResult, BaseAgent, register_agent

PLACEHOLDER = re.compile(r"(?i)your|example|changeme|xxx|dummy|fake|placeholder|<|\$\{|test")

#: (pattern, severity, message, suggestion)
SECURITY_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (re.compile(r"(?<![\w.])eval\s*\("), "major", "eval() can execute arbitrary code.",
     "Parse input explicitly, e.g. json.loads or ast.literal_eval."),
    (re.compile(r"(?<![\w.])exec\s*\("), "major", "exec() can execute arbitrary code.", "Remove dynamic code execution."),
    (re.compile(r"shell\s*=\s*True"), "major", "subprocess with shell=True allows shell injection.",
     "Pass the command as a list with shell=False."),
    (re.compile(r"\bos\.system\s*\("), "major", "os.system() runs commands through the shell.",
     "Use subprocess.run([...], check=True)."),
    (re.compile(r"\bpickle\.loads?\s*\("), "minor", "Unpickling untrusted data can execute code.",
     "Use JSON for data from users or files."),
    (re.compile(r"\byaml\.load\s*\((?![^)]*Loader\s*=\s*yaml\.SafeLoader)"), "major",
     "yaml.load without SafeLoader can build arbitrary objects.", "Use yaml.safe_load()."),
    (re.compile(r"verify\s*=\s*False"), "major", "TLS certificate verification is disabled.", "Keep verify=True."),
    (re.compile(r"""\.execute\(\s*f["']"""), "major", "SQL built with an f-string is open to injection.",
     "Use parameterized queries."),
    (re.compile(r"""\.execute\([^)]*["']\s*%\s"""), "major", "SQL built with % formatting is open to injection.",
     "Use parameterized queries."),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "blocker", "AWS access key in source code.", "Remove it and rotate the key."),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "blocker", "Private key in source code.",
     "Remove it and load keys from a secure location."),
]
SECRET_ASSIGNMENT = re.compile(r"""(?i)\b(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*["']([^"'\s]{8,})["']""")
RUFF_SEVERITY = {"E9": "blocker", "F63": "major", "F7": "major", "F82": "major", "B": "minor", "F": "minor"}


def _ruff_severity(code: str) -> str:
    for prefix in ("E9", "F63", "F7", "F82", "B", "F"):
        if code.startswith(prefix):
            return RUFF_SEVERITY[prefix]
    return "minor"


def find_ruff() -> str | None:
    found = shutil.which("ruff")
    if found:
        return found
    local = Path(sys.executable).parent / ("ruff.exe" if sys.platform == "win32" else "ruff")
    return str(local) if local.exists() else None


@register_agent
class ReviewerAgent(BaseAgent):
    name = "reviewer"
    title = "Reviewer"
    description = "Checks the code for bugs, security issues and style before anything is merged."
    icon = "shield"
    color = "purple"

    async def run(self, ctx: AgentContext, task=None) -> AgentResult:
        settings = ctx.settings.review
        if not settings.enabled:
            ctx.set_agent(self.name, "skipped", "Review disabled")
            return AgentResult(status="skipped", summary="Review disabled")
        ctx.set_agent(self.name, "running", "Running static checks")
        findings: list[ReviewFinding] = []
        if settings.static_checks:
            findings += self.static_findings(ctx)
        if settings.ruff:
            findings += await asyncio.to_thread(self.ruff_findings, ctx.workspace.root)
        if findings:
            ctx.log(self.name, f"Static analysis: {len(findings)} finding(s)")

        verdict, summary = "approve", "Static checks passed."
        if settings.llm_review:
            ctx.set_agent(self.name, "running", "Reviewing the code")
            ctx.log(self.name, "Reviewing the code for bugs, security and style")
            verdict, summary, llm_findings = await self.llm_review(ctx, findings)
            findings += llm_findings

        findings = self._dedupe(findings)
        blocking = [f for f in findings if f.severity in settings.block_on]
        report = ReviewReport(
            iteration=ctx.state.iteration,
            verdict="changes_requested" if blocking else verdict,  # type: ignore[arg-type]
            summary=summary,
            findings=findings,
            blocking=bool(blocking),
        )
        ctx.state.reviews.append(report)
        ctx.save("reviews")
        if blocking:
            message = f"{len(blocking)} blocking finding(s) of {len(findings)}"
            ctx.log(self.name, f"Changes requested: {message}", level="error")
            ctx.set_agent(self.name, "error", message)
            feedback = "CODE REVIEW REQUESTED CHANGES:\n" + "\n".join(
                f"- [{f.severity}] {f.file}:{f.line} {f.message}" + (f" Fix: {f.suggestion}" if f.suggestion else "")
                for f in blocking[:15]
            )
            return AgentResult(status="blocked", summary=message, feedback=[feedback])
        message = "Approved" + (f" with {len(findings)} minor note(s)" if findings else "")
        ctx.log(self.name, message, level="success")
        ctx.set_agent(self.name, "done", message)
        return AgentResult(summary=message)

    # ------------------------------------------------------------------ static analysis
    def static_findings(self, ctx: AgentContext) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        for rel in ctx.workspace.list_files():
            if not rel.endswith(".py"):
                continue
            in_tests = rel.startswith("tests/") or rel.rsplit("/", 1)[-1].startswith("test_")
            for number, line in enumerate((ctx.workspace.read(rel) or "").splitlines(), start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                for pattern, severity, message, suggestion in SECURITY_RULES:
                    if pattern.search(line) and (not in_tests or severity == "blocker"):
                        findings.append(ReviewFinding(severity=severity, category="security", file=rel, line=number,  # type: ignore[arg-type]
                                                      message=message, suggestion=suggestion, source="static"))
                match = SECRET_ASSIGNMENT.search(line)
                if match and not in_tests and not PLACEHOLDER.search(match.group(2)):
                    findings.append(ReviewFinding(severity="blocker", category="security", file=rel, line=number,
                                                  message="Possible hard-coded secret.",
                                                  suggestion="Read it from an environment variable.", source="static"))
        return findings

    @staticmethod
    def ruff_findings(root: Path) -> list[ReviewFinding]:
        ruff = find_ruff()
        if not ruff:
            return []
        cmd = [ruff, "check", "--isolated", "--no-cache", "--output-format", "json",
               "--select", "E9,F63,F7,F82,F401,F841,B006,B008,B904", "."]
        try:
            result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=120)
            items = json.loads(result.stdout or "[]")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return []
        findings = []
        for item in items:
            filename = Path(item.get("filename", ""))
            try:
                rel = filename.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                rel = filename.name
            code = item.get("code") or ""
            findings.append(ReviewFinding(
                severity=_ruff_severity(code),  # type: ignore[arg-type]
                category="bug" if code.startswith(("E9", "F63", "F7", "F82")) else "style",
                file=rel, line=int((item.get("location") or {}).get("row") or 0),
                message=f"{code}: {item.get('message', '')}", suggestion="", source="ruff",
            ))
        return findings

    # ------------------------------------------------------------------ LLM review
    async def llm_review(self, ctx: AgentContext, static: list[ReviewFinding]) -> tuple[str, str, list[ReviewFinding]]:
        state = ctx.state
        settings = ctx.settings.context
        lines = [
            f"PACKAGE: {state.plan.package_name if state.plan else ''}",
            f"UI: {state.options.ui}",
            "REQUIREMENTS:", *[f"- {r}" for r in (state.requirements.functional if state.requirements else [])],
        ]
        if state.test_reports:
            last = state.test_reports[-1]
            lines.append(f"TEST RESULTS: {last.passed} passed, {last.failed} failed, {last.errors} errors")
        if static:
            lines.append("STATIC ANALYSIS ALREADY REPORTED:")
            lines += [f"- {f.file}:{f.line} {f.message}" for f in static[:30]]
        files = ctx.workspace.list_files()
        ordered = [f for f in files if not f.startswith("tests/")] + [f for f in files if f.startswith("tests/")]
        budget = settings.max_context_chars
        lines.append("FILES:")
        for rel in ordered:
            if not rel.endswith((".py", ".txt", ".toml", ".md", ".html", ".cfg", ".ini", ".yaml", ".yml")):
                continue
            content = ctx.workspace.read(rel, max_chars=settings.max_file_chars) or ""
            if len(content) > budget:
                continue
            budget -= len(content)
            numbered = "\n".join(f"{i:4} {line}" for i, line in enumerate(content.splitlines(), start=1))
            lines.append(f'<file path="{rel}">\n{numbered}\n</file>')
        try:
            data = await ctx.chat_json(self.name, "reviewer.review", ctx.prompt("reviewer"), "\n".join(lines))
        except Exception as exc:
            ctx.log(self.name, f"LLM review unavailable ({exc}); relying on static checks", level="warn")
            return "approve", "Static checks only (the LLM review failed).", []
        if not isinstance(data, dict):
            return "approve", "", []
        findings = []
        for raw in data.get("findings") or []:
            if not isinstance(raw, dict) or not raw.get("message"):
                continue
            severity = str(raw.get("severity") or "minor").lower()
            if severity not in {"blocker", "major", "minor", "info"}:
                severity = "minor"
            try:
                line = int(raw.get("line") or 0)
            except (TypeError, ValueError):
                line = 0
            findings.append(ReviewFinding(
                severity=severity,  # type: ignore[arg-type]
                category=str(raw.get("category") or "bug")[:20],
                file=ctx.workspace.normalize(str(raw.get("file") or "")),
                line=line, message=str(raw["message"])[:600], suggestion=str(raw.get("suggestion") or "")[:600],
                source="llm",
            ))
        verdict = "changes_requested" if str(data.get("verdict")) == "changes_requested" else "approve"
        return verdict, str(data.get("summary") or "").strip(), findings

    @staticmethod
    def _dedupe(findings: list[ReviewFinding]) -> list[ReviewFinding]:
        seen: set[tuple[str, int, str]] = set()
        unique = []
        for finding in findings:
            key = (finding.file, finding.line, finding.message[:80])
            if key not in seen:
                seen.add(key)
                unique.append(finding)
        order = {"blocker": 0, "major": 1, "minor": 2, "info": 3}
        return sorted(unique, key=lambda f: (order.get(f.severity, 4), f.file, f.line))
