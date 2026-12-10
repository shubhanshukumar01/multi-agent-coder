"""Example custom quality gate: public functions and classes need a docstring.

Enable it in ``agentcoder.yaml``::

    custom_agents:
      docstring_gate: examples/plugins/docstring_gate.py:DocstringGate
    workflow:
      gates: [tester, reviewer, docstring_gate]

Gates run after the planned tasks. A gate that returns ``status="blocked"`` with ``feedback``
sends that feedback to the Coder for a fix round, exactly like a failing test does.
"""

from __future__ import annotations

import ast

from agentcoder.agents import AgentContext, AgentResult, BaseAgent


class DocstringGate(BaseAgent):
    name = "docstring_gate"
    title = "Docs"
    description = "Checks that public functions and classes have docstrings."
    icon = "doc"
    color = "teal"

    strict = False
    """False: report missing docstrings but let the work through. True: block until they are added."""

    async def run(self, ctx: AgentContext, task: object = None) -> AgentResult:
        ctx.set_agent(self.name, "running", "Checking docstrings")
        missing: list[str] = []
        for rel in ctx.workspace.list_files():
            filename = rel.rsplit("/", 1)[-1]
            if not rel.endswith(".py") or rel.startswith("tests/") or filename.startswith("test_") or filename == "conftest.py":
                continue
            try:
                tree = ast.parse(ctx.workspace.read(rel) or "")
            except SyntaxError:
                continue  # the Tester reports syntax errors
            for node in ast.walk(tree):
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and not node.name.startswith("_")
                    and ast.get_docstring(node) is None
                ):
                    missing.append(f"{rel}:{node.lineno} {node.name}")

        if not missing:
            ctx.set_agent(self.name, "done", "All public code documented")
            ctx.log(self.name, "Every public function and class has a docstring", level="success")
            return AgentResult(summary="All public functions and classes have docstrings.")

        summary = f"{len(missing)} public function(s) or class(es) without a docstring"
        ctx.log(self.name, summary, level="warn" if self.strict else "info")
        if not self.strict:
            ctx.set_agent(self.name, "done", f"{len(missing)} missing (advisory)")
            return AgentResult(summary=summary, data={"missing": missing})
        ctx.set_agent(self.name, "done", f"Sent {len(missing)} back")
        return AgentResult(
            status="blocked",
            summary=summary,
            feedback=["Add a one-line docstring to: " + ", ".join(missing[:25])],
            data={"missing": missing},
        )
