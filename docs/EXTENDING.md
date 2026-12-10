# Extending Multi-Agent Coder

Four extension points cover most organisational needs. None of them requires changing the package.

## 1. Add an agent or a quality gate

An agent is a class with one async method. This gate fails the work if a generated file uses `print` instead of your logging library:

```python
# company_agents/logging_gate.py
from agentcoder.agents import AgentContext, AgentResult, BaseAgent


class LoggingGate(BaseAgent):
    name = "logging_gate"        # must match the key in custom_agents
    title = "Logging"            # shown in the pipeline
    description = "Generated code must use company_logging, not print()."
    icon = "shield"              # sparkles, search, code, flask, shield, doc, box, bolt, key, lock, ...
    color = "purple"             # indigo, teal, blue, green, purple, orange, gray

    async def run(self, ctx: AgentContext, task=None) -> AgentResult:
        ctx.set_agent(self.name, "running", "Checking logging")
        offenders = [
            path for path in ctx.workspace.list_files()
            if path.endswith(".py") and not path.startswith("tests/")
            and "print(" in (ctx.workspace.read(path) or "")
        ]
        if not offenders:
            ctx.set_agent(self.name, "done", "OK")
            return AgentResult(summary="No print() calls")
        ctx.log(self.name, f"print() used in {len(offenders)} file(s)", level="warn")
        ctx.set_agent(self.name, "done", "Sent back to the Coder")
        return AgentResult(
            status="blocked",
            summary="print() found",
            feedback=[f"Replace print() with company_logging.get_logger(__name__) in: {', '.join(offenders)}"],
        )
```

Register it and put it in the workflow:

```yaml
custom_agents:
  logging_gate: company_agents.logging_gate:LoggingGate    # or a file path: path/to/file.py:LoggingGate
workflow:
  gates: [tester, reviewer, logging_gate]
```

How results are used:

| `AgentResult.status` | In `task_pipeline` | In `gates` |
| --- | --- | --- |
| `ok` | continue with the next agent | the gate passed |
| `blocked` | (treated as ok) | `feedback` becomes a fix task for the Coder |
| `failed` | the task is marked failed | (treated as passed; log why) |
| `skipped` | continue | the gate passed |

Agents in `task_pipeline` receive the current `Task` (`task.id`, `task.title`, `task.description`, `task.files`, `task.acceptance`). Gates receive `None`.

Useful context methods:

```python
text = await ctx.chat(self.name, "my_gate.check", system_prompt, user_prompt)      # streamed live to the UI
data = await ctx.chat_json(self.name, "my_gate.check", system_prompt, user_prompt)  # parsed JSON
ctx.write_file("docs/usage.md", content, agent=self.name)                          # recorded with a diff
answer = await ctx.human.ask(kind="input", agent=self.name, title="Which database?", message="...")
ctx.state.requirements, ctx.state.plan, ctx.state.test_reports                     # the shared state
ctx.save("warnings")                                                               # persist and push a change
```

A working example ships in [examples/plugins/docstring_gate.py](../examples/plugins/docstring_gate.py).

You can also replace a built-in agent: register your class under an existing name (for example `reviewer`) with `@register_agent` in a module you import, or point `custom_agents.reviewer` at it.

## 2. Add an LLM provider

Most internal model servers already speak the OpenAI API. Configure them as `openai_compatible` and you are done (see [CONFIGURATION.md](CONFIGURATION.md)). For anything else, subclass `LLMProvider`:

```python
# company_llm/bedrock.py
from agentcoder.llm import LLMProvider, LLMResponse


class BedrockProvider(LLMProvider):
    type_name = "bedrock"
    needs_api_key = False

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        # call your API with httpx (use self.client() so timeouts and test transports apply);
        # call on_token(text) for each streamed chunk if on_token is given
        text = "..."
        return LLMResponse(text=text, model=model, input_tokens=0, output_tokens=0)

    async def list_models(self):
        return [{"id": "anthropic.claude-sonnet"}]
```

```yaml
custom_providers:
  bedrock: company_llm.bedrock:BedrockProvider
providers:
  bedrock:
    type: bedrock
    label: AWS Bedrock
    models: [anthropic.claude-sonnet]
default_model: { provider: bedrock, model: anthropic.claude-sonnet }
```

`LLMProvider.complete()` adds retries with backoff, `<think>` stripping, and error handling around your `_complete`. Raise `LLMError(message, status=..., retryable=...)` for API errors.

## 3. Change the prompts

The prompts are Markdown templates in [src/agentcoder/prompts](../src/agentcoder/prompts):

| File | Used by | Variables |
| --- | --- | --- |
| `supervisor_analyze.md` | Supervisor: requirements and questions | `$max_questions` |
| `supervisor_plan.md` | Supervisor: the plan | `$ui_guidelines`, `$max_tasks` |
| `supervisor_summary.md` | Supervisor: summary for the approver | |
| `code_search.md` | Code search | `$max_files` |
| `coder.md` | Coder | |
| `tester.md` | Tester: generating tests | |
| `reviewer.md` | Reviewer | |

Copy the ones you want to change into a folder and set `prompts_dir: ./company-prompts`. Typical changes: required libraries, project layout, docstring and logging conventions, security rules, the house style of READMEs. Keep the output format instructions (JSON shapes, `<file path="...">` blocks) intact; the agents parse them.

## 4. Integrate through the API

Everything the UI does is available to other systems:

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/runs` | Start a run. Multipart: `brd` file or `brd_text`, `project_name`, `ui`, `notes`, `provider`, `model`, `seed_path`. |
| `GET` | `/api/runs`, `/api/runs/{id}` | List runs, full shared state. |
| `POST` | `/api/runs/{id}/respond/{request_id}` | Answer a question or approval: `{"response": {"answers": {...}}}` or `{"response": {"decision": "approve"}}`. |
| `POST` | `/api/runs/{id}/cancel` | Stop a run. |
| `GET` | `/api/runs/{id}/files`, `/file?path=`, `/download` | Browse or download the result. |
| `WS` | `/api/runs/{id}/ws` | Snapshot, then live events. |
| `WS` | `/api/ws` | Run summaries and human requests across all runs. |
| `GET/PUT` | `/api/settings` | Read or change settings (keys are write-only). |
| `GET` | `/api/ollama/models`; `POST /api/ollama/pull` | Installed Ollama models; install one (NDJSON progress). |

FastAPI also serves interactive API docs at `/docs`.

Ideas: start a run from a ticket in your service desk and post the approval link back; send `human.request` events to Teams or Slack; run headless in CI with `agentcoder run brd.md --yes`.

## Embedding the engine in Python

```python
import asyncio
from agentcoder.config import ConfigStore
from agentcoder.runs import RunManager
from agentcoder.state import RunOptions

async def main():
    config = ConfigStore(overrides={"default_model": {"provider": "ollama", "model": "qwen3:8b"}})
    manager = RunManager(config)
    run = await manager.create(
        brd_filename="brd.md",
        brd_bytes=open("brd.md", "rb").read(),
        options=RunOptions(project_name="Invoice matching", ui="streamlit"),
        responder=lambda request: {"decision": "approve"} if request.kind != "questions" else {"answers": {}},
    )
    await run.task
    print(run.state.status, run.state.output_path)

asyncio.run(main())
```
