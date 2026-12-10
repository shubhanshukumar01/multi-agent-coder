# Contributing

Thanks for helping. Bug reports, docs fixes, new gates and providers are all welcome.

## Set up

```bash
git clone https://github.com/shubhanshukumar01/multi-agent-coder.git
cd multi-agent-coder
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

## Check your change

```bash
pytest                          # no network or API keys needed
ruff check src tests examples
agentcoder serve --open         # try it in the browser; the Demo provider needs no model
```

The tests use the offline Demo provider (`src/agentcoder/llm/mock.py`) for full runs and `httpx.MockTransport` for each LLM provider, so they are fast and deterministic. Please add a test with every change in behaviour.

## Guidelines

- Keep the core small. Organisation-specific behaviour belongs in a plugin (custom agent, provider or prompts); see [docs/EXTENDING.md](docs/EXTENDING.md).
- The web UI has no build step: plain ES modules and one stylesheet. All dynamic text goes through `h()` in `dom.js` (text nodes, never `innerHTML`).
- Providers use `httpx` directly, no vendor SDKs.
- Never log or return API keys.
- Prompts are part of the behaviour: if you change one, run a real model on a sample BRD and describe the effect in the pull request.

## Pull requests

Describe what changed and why, how you tested it, and include a screenshot for UI changes.
