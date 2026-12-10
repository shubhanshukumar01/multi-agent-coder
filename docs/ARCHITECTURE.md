# Architecture

Multi-Agent Coder is one Python package (`agentcoder`) with no build step for the UI. This page explains how a run flows through it and where each piece lives.

## Overview

```mermaid
flowchart TB
    subgraph Browser
        UI[Web UI<br/>vanilla ES modules]
    end
    subgraph Server["agentcoder serve (FastAPI)"]
        API[REST API] --> RM[RunManager]
        WS[WebSockets] --- BUS
        RM --> RUN[Run]
        RUN --> ORCH[Orchestrator]
        ORCH --> AG[Agents]
        AG --> CTX[AgentContext]
        CTX --> LLM[LLM providers]
        CTX --> WSP[Workspace<br/>git repo per run]
        CTX --> BUS[EventBus]
        CTX --> HG[HumanGateway]
        CTX --> ST[(SharedState<br/>state.json)]
        BUS --> EV[(events.jsonl)]
    end
    UI -- HTTP --> API
    UI <-- live events --> WS
    LLM --> P[(Ollama / OpenAI / Anthropic /<br/>Gemini / Grok / gateway)]
```

## A run, step by step

1. `POST /api/runs` uploads the BRD. `brd.extract_text` turns Markdown, text, PDF, Word or HTML into plain text.
2. `RunManager.create` runs a **preflight** (is there an API key? is Ollama running, with the model installed?) so configuration problems fail in the form, not halfway through a run.
3. A `Run` gets its own folder under `<data_dir>/runs/<run_id>/` with `state.json`, `events.jsonl`, and a `workspace/` git repository (branches `main` and `agents/work`).
4. The `Orchestrator` executes the workflow:

| Phase | Who | What happens |
| --- | --- | --- |
| analyzing | Supervisor | Extracts requirements, assumptions and open questions (JSON). |
| clarifying | Supervisor + you | Only if a question blocks the work (`hitl.mode: auto`), or always (`always`). Answers become decisions in the shared state. |
| planning | Supervisor | Writes a plan of at most `workflow.max_tasks` tasks, with files and acceptance criteria. Optional plan approval. |
| building | `workflow.task_pipeline` | For each task: Code search, then Coder. Each task is committed to `agents/work`. |
| testing / reviewing | `workflow.gates` | Tester and Reviewer check the whole project. A gate that returns `blocked` sends feedback to the Coder as a fix task (`FIX1`, `FIX2`, ...), up to `workflow.max_fix_iterations`. |
| summarizing | Supervisor | Writes a short summary for you. |
| awaiting_approval | You | Approve, request changes (another fix round with your comment), or reject. |
| merging | Supervisor | `git merge --no-ff agents/work` into `main`, then exports the project to `output_dir`. |

If the fix-round budget runs out, the run does not fail: the open issues are shown to you in the approval sheet so you decide.

## Shared state

`state.SharedState` (pydantic) is the single source of truth every agent reads and writes:

- the task: BRD text, run options (project name, interface, notes, model), requirements, clarifications
- the plan: tasks with status (`pending`, `in_progress`, `done`, `failed`)
- `relevant_files`, `files_changed` (with diffs), `test_reports`, `reviews`
- `human_requests` and `approval`
- per-agent status, token usage per model, warnings, the summary and the output path

Agents change state through `AgentContext.save("field", ...)`, which persists `state.json` atomically and emits a `state.patch` event with only the changed fields. The UI applies the patch and re-renders just the affected parts.

## Events

`events.EventBus` gives each event a sequence number and fans it out to WebSocket subscribers. Persisted events go to `events.jsonl`, so reopening a run (or restarting the server) replays the timeline.

| Event | Persisted | Purpose |
| --- | --- | --- |
| `agent.log` | yes | Timeline messages (`info`, `success`, `warn`, `error`, `attention`, `muted`). |
| `agent.status` | yes | An agent became `running`, `waiting`, `done`, `error` or `skipped`. |
| `file.changed` | yes | Path, action, additions, deletions. |
| `llm.start`, `llm.delta` | no | Live token stream for the "Live output" panel. |
| `llm.end` | yes | Model, purpose, tokens, duration, errors. |
| `human.request`, `human.resolved` | yes | Questions and approvals. |
| `run.status` | yes | Status and phase changes. |
| `state.patch` | no | Changed fields of the shared state. |

`/api/ws` is a global channel with run summaries (`run.created`, `run.summary`, `run.deleted`, `human.request`) for the sidebar and notifications.

## Human in the loop

`hitl.HumanGateway.ask()` stores a `HumanRequest` in the state, emits `human.request`, and awaits a future. `POST /api/runs/{id}/respond/{request_id}` resolves it. The CLI and the tests plug in a `responder` callback instead. Request kinds: `questions`, `confirm_requirements`, `plan_approval`, `merge_approval`, `input`.

## Agents

Every agent is a `BaseAgent` subclass with one method, `async run(ctx, task) -> AgentResult`. `AgentContext` gives it everything it needs:

- `ctx.chat(agent, purpose, system, user)` and `ctx.chat_json(...)`: model calls with live streaming, usage accounting and one automatic retry for invalid JSON
- `ctx.workspace`: safe file access (no absolute paths, `..` or `.git`), search, a repository map with function signatures
- `ctx.write_file(...)` and `ctx.delete_file(...)`: record a `FileChange` with a diff and emit `file.changed`
- `ctx.log`, `ctx.set_agent`, `ctx.set_phase`, `ctx.save`
- `ctx.human.ask(...)`: ask the person
- `ctx.prompt(name, **vars)`: load a prompt template (custom `prompts_dir` first)

| Agent | File | Notes |
| --- | --- | --- |
| Supervisor | `agents/supervisor.py` | analyze, clarify, plan, summarize. Interface guidelines per UI kind. |
| Code search | `agents/code_search.py` | Task files, paths mentioned in feedback, keyword ranking; asks the model only when there are too many candidates. |
| Coder | `agents/coder.py` | Returns whole files in `<file path="...">` blocks (robust with small local models); one retry if nothing parseable came back. |
| Tester | `agents/tester.py` | Syntax check, generates tests if missing, per-run virtualenv, `pytest` with JUnit XML parsing. |
| Reviewer | `agents/reviewer.py` | Regex security rules, hard-coded secret detection, `ruff`, LLM review. Blocks on `review.block_on` severities. |

## LLM providers

`llm/base.py` defines `LLMProvider.complete()` with retries (backoff on 408/409/425/429/5xx, never after tokens were streamed), `<think>` block stripping, and a uniform `LLMResponse`. Providers use plain `httpx`, no vendor SDKs:

| Type | File | API |
| --- | --- | --- |
| `ollama` | `llm/ollama.py` | `/api/chat` (NDJSON stream), `/api/tags`, `/api/pull` |
| `openai` | `llm/openai_compat.py` | Chat Completions (SSE). Reasoning models get `max_completion_tokens` and no temperature. |
| `grok` | `llm/openai_compat.py` | xAI, OpenAI-compatible |
| `openai_compatible` | `llm/openai_compat.py` | LiteLLM, vLLM, LM Studio, company gateways |
| `anthropic` | `llm/anthropic.py` | Messages API (SSE) |
| `gemini` | `llm/gemini.py` | `generateContent` / `streamGenerateContent?alt=sse` |
| `mock` | `llm/mock.py` | Scripted offline team for demos and tests |

## Workspace and delivery

`workspace.Workspace` owns the run's git repository. Every planned task and fix round becomes a commit on `agents/work`; approval merges it into `main` with `--no-ff`, so the history shows exactly what the agents did. `.venv`, caches and build output are excluded through `.git/info/exclude`. On approval the project is copied to `output_dir/<package>-<run_id>` (with its git history); `GET /api/runs/{id}/download` returns a zip.

## Web UI

`src/agentcoder/web/` is served at `/` and `/assets`. No framework and no build step:

| File | Role |
| --- | --- |
| `js/app.js` | Router, sidebar, global WebSocket, notifications |
| `js/newrun.js` | Start screen: BRD upload, options, model |
| `js/runview.js` | Live run view: pipeline, stats, activity, plan, files, tests, review, summary |
| `js/hitl.js` | Human-input sheets (questions, approvals) |
| `js/settings.js` | Settings drawer: providers, keys, Ollama models and install, per-agent models, workflow |
| `js/dom.js`, `js/api.js`, `js/store.js` | Helpers, API client, shared vocabulary |
| `css/styles.css` | The design system (light and dark) |

## Module map

```
src/agentcoder/
├── cli.py               agentcoder serve | run | models | pull | init
├── server.py            FastAPI app: REST, WebSockets, static UI
├── runs.py              Run, RunManager (create, preflight, respond, cancel, delete)
├── orchestrator.py      the workflow
├── state.py             shared state models
├── config.py            layered configuration, secrets, model resolution
├── events.py            EventBus
├── hitl.py              HumanGateway
├── workspace.py         git workspace, safe file access, repo map
├── brd.py               BRD text extraction
├── prompting.py         prompt templates
├── jsonutil.py          robust JSON extraction from model output
├── agents/              the agents
├── llm/                 the providers
├── prompts/             prompt templates (Markdown)
├── samples/             sample BRDs
└── web/                 the UI
```
