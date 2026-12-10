# Configuration

## Where settings come from

Later layers win:

1. Built-in defaults: `src/agentcoder/default_config.yaml`
2. Your config file: `./agentcoder.yaml` in the folder where you start `agentcoder`, or the file in `$AGENTCODER_CONFIG`, or `--config path.yaml`
3. Settings changed in the UI: `<data_dir>/settings.json`
4. API keys: `<data_dir>/secrets.json` (saved from the UI), then `api_key` in the config file, then environment variables

`agentcoder init` writes a complete, commented `agentcoder.yaml` to start from. [agentcoder.example.yaml](../agentcoder.example.yaml) shows the options organisations change most.

To give a team fixed settings, ship an `agentcoder.yaml` and set `AGENTCODER_CONFIG`. Anything the UI changes is stored per user in `settings.json`; delete that file to return to the config file.

## Models

```yaml
default_model:
  provider: ollama          # a key under providers
  model: qwen3:8b
  temperature: 0.2          # ignored by models that don't support it (o-series, GPT-5)
  max_tokens: 16384

agent_models:               # optional, per agent
  coder:    { provider: anthropic, model: claude-sonnet-5-5 }
  reviewer: { provider: openai,    model: gpt-5-mini }
```

Resolution order for an agent: `agent_models.<agent>` > the model chosen for the run (start screen or `--provider/--model`) > `default_model`.

## Providers

```yaml
providers:
  ollama:
    base_url: http://gpu-box:11434      # default: $OLLAMA_HOST or http://localhost:11434
    options:
      num_ctx: 16384                    # any Ollama option; prompts here are long
      think: false                      # turn off thinking on hybrid reasoning models
      keep_alive: 30m
  openai:
    api_key_env: OPENAI_API_KEY         # default
    base_url: https://api.openai.com/v1
    models: [gpt-5, gpt-5-mini]         # suggestions shown in the UI
    timeout: 600
  company_gateway:
    type: openai_compatible             # LiteLLM, vLLM, LM Studio, Azure proxy, ...
    label: Company gateway
    base_url: https://llm.example.internal/v1
    api_key_env: COMPANY_LLM_KEY
    models: [gpt-4o, llama-3.1-70b]
```

| Field | Meaning |
| --- | --- |
| `type` | `ollama`, `openai`, `anthropic`, `gemini`, `grok`, `openai_compatible`, `mock`, or a type from `custom_providers`. Defaults to the key name. |
| `label` | Name shown in the UI. |
| `api_key` | Prefer `api_key_env` or the UI; don't commit keys. |
| `api_key_env` | Environment variable with the key. Defaults: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `GOOGLE_API_KEY`, `XAI_API_KEY` or `GROK_API_KEY`. |
| `base_url` | Endpoint override (proxy, gateway, regional endpoint). |
| `models` | Model ids suggested in the UI. Ollama lists installed models live instead. |
| `timeout` | Seconds per request (default 600). |
| `options` | Provider-specific options (Ollama `options`, `think`, `keep_alive`; Demo `delay`). |

## Workflow

```yaml
workflow:
  task_pipeline: [code_search, coder]   # agents run for every planned task, in order
  gates: [tester, reviewer]             # run over the whole project after the tasks
  short_circuit_gates: true             # stop at the first gate that blocks
  max_fix_iterations: 3                 # fix rounds before handing open issues to you
  max_tasks: 8                          # upper bound for the plan
  require_plan_approval: false
  require_merge_approval: true
```

Any registered agent name can go in `task_pipeline` or `gates`, including your own (see [EXTENDING.md](EXTENDING.md)).

## Human in the loop

```yaml
hitl:
  mode: auto                     # auto: ask only about blocking gaps
                                 # always: always confirm the requirements
                                 # never: never ask; record assumptions instead
  max_questions: 5
  question_timeout_seconds: null # set e.g. 3600 to continue with best judgment if nobody answers
```

The merge approval is controlled by `workflow.require_merge_approval`, not by `hitl.mode`.

## Testing

```yaml
testing:
  enabled: true
  isolation: venv            # venv: per-run virtualenv in the workspace (.venv)
                             # current: the server's own Python (faster, no isolation)
  install_requirements: true # pip install -r requirements.txt into the venv
  generate_tests_if_missing: true
  timeout_seconds: 300
  install_timeout_seconds: 900
  pytest_args: ["-q", "--tb=short", "-p", "no:cacheprovider"]
```

The virtualenv is reused between fix rounds and only reinstalled when `requirements.txt` changes.

## Review

```yaml
review:
  enabled: true
  llm_review: true           # AI review of bugs, security, style
  static_checks: true        # regex security rules and hard-coded secrets
  ruff: true                 # ruff with a focused rule set (syntax errors, undefined names, ...)
  block_on: [blocker, major] # severities that send the work back to the Coder
```

## Context budget

Limits for what goes into prompts. Raise them for large-context models, lower them for small local models.

```yaml
context:
  max_brd_chars: 60000
  max_file_chars: 14000      # per file shown to the Coder
  max_context_chars: 48000   # all files shown to the Coder for one task
  max_relevant_files: 8
  repo_map_chars: 8000
```

## Paths and server

```yaml
data_dir: ~/.agentcoder      # runs, workspaces, settings.json, secrets.json
output_dir: ./output         # approved projects are exported here
prompts_dir: null            # folder of *.md files that replace built-in prompts
server:
  host: 127.0.0.1            # use 0.0.0.0 only behind an authenticating proxy
  port: 8765
```

Environment variables: `AGENTCODER_CONFIG`, `AGENTCODER_DATA_DIR`, `OLLAMA_HOST`, and the API key variables above.

## Extensions

```yaml
custom_agents:
  docstring_gate: examples/plugins/docstring_gate.py:DocstringGate   # or package.module:Class
custom_providers:
  bedrock: my_company.llm.bedrock:BedrockProvider
```
