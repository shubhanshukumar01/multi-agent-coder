# Multi-Agent Coder

[![CI](https://github.com/shubhanshukumar01/multi-agent-coder/actions/workflows/ci.yml/badge.svg)](https://github.com/shubhanshukumar01/multi-agent-coder/actions/workflows/ci.yml)

Upload a Business Requirements Document (BRD). A small team of AI agents reads it, plans the work, writes a Python tool, tests it, reviews it, and asks you to approve before anything is merged. You watch every step live in a clean web UI.

It is built for the people who own a process (finance, operations, HR, supply chain) and want a working tool for it, and for the developers who want to adapt the framework to their organisation.

- **Any model:** Ollama (local, free), OpenAI, Anthropic, Gemini, Grok, or any OpenAI-compatible gateway. Pick it in the UI or in config, per run or per agent.
- **Human in the loop, only when needed:** the agents ask questions only when the BRD leaves a decision open, and always ask before merging.
- **Real results:** a git repository per run, real `pytest` runs in an isolated virtualenv, static security checks, `ruff`, and an AI code review.
- **Configurable:** the workflow, prompts, agents and providers are all plain config and small Python classes.

## How it works

```mermaid
flowchart LR
    BRD[/BRD: md, pdf, docx/] --> S
    subgraph Team
        S[Supervisor<br/>requirements and plan] --> CS[Code search<br/>relevant files]
        CS --> C[Coder<br/>writes changes]
        C -->|next task| CS
        C --> T[Tester<br/>runs pytest]
        T --> R[Reviewer<br/>bugs, security, style]
        T -->|failures| C
        R -->|blocking findings| C
    end
    S <-.->|only if a decision is needed| H((You))
    R --> A{Your approval}
    A -->|approve| M[Merge to main<br/>export the tool]
    A -->|request changes| C
```

1. **Supervisor** reads the BRD, extracts requirements, and asks you questions only if something blocking is unclear. Then it writes a plan of small tasks.
2. **Code search** finds the files that matter for each task (useful when you extend existing code).
3. **Coder** writes the changes for each task. Each task is committed to the `agents/work` branch.
4. **Tester** writes tests if there are none, installs requirements into a per-run virtualenv, and runs `pytest`. Failures go back to the Coder.
5. **Reviewer** runs static security checks, hard-coded secret detection, `ruff`, and an AI review. Blocking findings go back to the Coder.
6. **You** review the changes, test results and review, then approve, request changes, or reject. Approved work is merged into `main` and exported to `./output`.

All agents share one state (task, requirements, plan, files changed, test results, reviews) that the UI shows in real time.

## Quick start

Requires Python 3.10+ and git.

```bash
git clone https://github.com/shubhanshukumar01/multi-agent-coder.git
cd multi-agent-coder
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
agentcoder serve --open
```

Open http://127.0.0.1:8765, click a sample BRD, and press **Start building**.

To try an analytics use case end to end, pick the **Monthly Revenue & Customer Analytics** sample, then test the tool the agents deliver with [examples/data/orders_sample.csv](examples/data/orders_sample.csv). The correct results are listed in [examples/data/README.md](examples/data/README.md).

- No model yet? Open **Settings** and pick **Demo**. It runs a scripted, offline team so you can see the whole flow in about a minute.
- **Ollama** (local and free): install it from [ollama.com](https://ollama.com). In **Settings → Ollama** you see every model installed on your machine; click one to use it, or type a name such as `qwen2.5-coder:7b` and press **Install** to download it with a progress bar.
- **Cloud models:** choose OpenAI, Anthropic, Gemini or Grok in **Settings**, paste an API key, and press **Test connection**. Keys are stored only on your machine (`~/.agentcoder/secrets.json`) and are never sent back to the browser. Environment variables work too: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `XAI_API_KEY`.

### Which model?

| Setup | Good choice | Notes |
| --- | --- | --- |
| Laptop, 16 GB RAM | `qwen2.5-coder:7b`, `qwen3:8b` (Ollama) | Free and private. Fine for small tools; expect more fix rounds. |
| Workstation GPU | `qwen2.5-coder:32b`, `deepseek-coder-v2:16b` | Noticeably better plans and code. |
| Best quality | Claude Sonnet / Opus, GPT-5, Gemini 2.5 Pro | Fastest path to a polished tool. |
| Mixed | Strong cloud model for the Coder, local model for Search | Set per-agent models in Settings. |

## What you get

For a BRD like "total weekly sales per region from a CSV export", the agents deliver a project such as:

```
output/regional_sales_summary-20261211-101500-ab12/
├── README.md               how to install and run it
├── requirements.txt
├── app.py                  optional web UI (Streamlit, Gradio or FastAPI)
├── regional_sales_summary/
│   ├── core.py             the business logic
│   └── cli.py              python -m regional_sales_summary ...
└── tests/test_core.py
```

Choose the interface on the start screen: none (command line), Streamlit, Gradio, or a FastAPI service. You can also download any run as a `.zip`, browse files and diffs in the UI, and see the git history the agents produced.

## The UI

- **Start screen:** drop a BRD (Markdown, text, PDF, Word or HTML) or paste it, name the project, pick the interface and the model.
- **Live run view:** the agent pipeline with the active agent highlighted, live token streaming of what each agent writes, an activity timeline, the plan with task status, files with diffs, test results, the review, and the final summary.
- **Human input:** when a decision is needed, a sheet slides up with the question, suggested answers, and room for context. A banner, a toast, a browser notification and the tab title (`(1) Input needed`) make sure you notice. If you close the sheet, the run waits until you respond.
- **Settings:** providers and keys, installed Ollama models with one-click install, per-agent models, human-in-the-loop options, and quality gates.

## Command line

```bash
agentcoder serve [--host 0.0.0.0] [--port 8765] [--open]
agentcoder run brd.pdf --name "Invoice matching" --ui streamlit --provider ollama --model qwen3:8b
agentcoder run brd.md --provider mock --yes          # no questions, auto-approve
agentcoder run brd.md --existing ./my-project       # extend an existing code base
agentcoder models --provider ollama                 # list models
agentcoder pull qwen2.5-coder:7b                    # install an Ollama model
agentcoder init                                     # write agentcoder.yaml to customise
```

`agentcoder run` asks its questions and the merge approval in the terminal.

## Configuration

Settings are layered: built-in defaults < `./agentcoder.yaml` (or `$AGENTCODER_CONFIG`) < what you change in the UI. A small example:

```yaml
default_model: { provider: ollama, model: qwen2.5-coder:7b }
agent_models:
  coder: { provider: anthropic, model: claude-sonnet-5-5 }

providers:
  company_gateway:                 # any OpenAI-compatible endpoint
    type: openai_compatible
    label: Company gateway
    base_url: https://llm.example.internal/v1
    api_key_env: COMPANY_LLM_KEY
    models: [gpt-4o]

workflow:
  gates: [tester, reviewer, docstring_gate]
  max_fix_iterations: 2
  require_plan_approval: true

custom_agents:
  docstring_gate: examples/plugins/docstring_gate.py:DocstringGate

prompts_dir: ./company-prompts     # override any built-in prompt
```

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for every option.

## Extending it for your organisation

- **Add an agent or quality gate** (licence check, internal style guide, security scanner): subclass `BaseAgent`, register it in `custom_agents`, and add it to `workflow.task_pipeline` or `workflow.gates`. A gate that returns `blocked` with feedback triggers a fix round. Example: [examples/plugins/docstring_gate.py](examples/plugins/docstring_gate.py).
- **Add an LLM provider** (internal model server, Bedrock, Vertex): subclass `LLMProvider` and list it in `custom_providers`. Most gateways already work as `openai_compatible`.
- **Change the prompts:** copy files from `src/agentcoder/prompts/` into your `prompts_dir` and edit them, for example to require your logging library or code layout.
- **Integrate:** everything the UI does goes through a small REST + WebSocket API (`/api/runs`, `/api/runs/{id}/ws`, ...), so you can trigger runs from a portal, a ticketing system, or CI.

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/EXTENDING.md](docs/EXTENDING.md).

## Security notes

- Generated code runs on your machine when the Tester runs `pytest`. Each run gets its own git workspace and, by default, its own virtualenv, but this is not a sandbox. Run it on a machine or container where that is acceptable, and review the code before you use it in production.
- The server binds to `127.0.0.1` by default and has no authentication. Put it behind your SSO proxy before exposing it to a network.
- API keys live in `~/.agentcoder/secrets.json` (or environment variables) and are never returned by the API.

More in [SECURITY.md](SECURITY.md).

## Development

```bash
pip install -e ".[dev]"
pytest            # 60+ tests, no network or API keys needed (they use the offline Demo provider)
ruff check src tests examples
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [roadmap](docs/ROADMAP.md).

## License

MIT. See [LICENSE](LICENSE).
