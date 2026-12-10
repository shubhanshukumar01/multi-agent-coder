# Roadmap

What exists today, and what would make the framework stronger. Contributions are welcome on any of these.

## Done in 0.1

- Supervisor, Code search, Coder, Tester and Reviewer agents with a shared state
- Questions only when the BRD leaves a blocking decision open; approval before merge
- Ollama (installed-model list and one-click install), OpenAI, Anthropic, Gemini, Grok, OpenAI-compatible gateways, offline Demo
- Per-run git workspace, per-task commits, merge on approval, export and zip download
- Real pytest runs in a per-run virtualenv, static security checks, ruff, AI review, bounded fix rounds
- Real-time web UI (pipeline, live token stream, activity, plan, files and diffs, tests, review, summary)
- CLI for headless runs; REST and WebSocket API
- Custom agents, gates, providers and prompts through config

## Next

- **Sandboxed test execution:** run the Tester inside Docker or a remote runner instead of a local virtualenv.
- **Authentication:** OIDC/SSO login, per-user runs and an approver role, so the server can be shared by a team.
- **Smarter edits for large code bases:** search/replace edit blocks instead of whole files, embeddings-based code search, and a repository index.
- **Parallel tasks:** run independent plan tasks concurrently in separate worktrees.
- **Cost controls:** token and cost budget per run, with a warning before it is exceeded.
- **More languages:** JavaScript/TypeScript and SQL projects with their own test and lint gates.
- **Notifications:** Slack, Teams and email adapters for human requests.
- **Delivery targets:** open a pull request on GitHub/GitLab/Azure DevOps instead of exporting a folder.
- **Evaluations:** a benchmark set of BRDs to compare models and prompt changes.

## Publishing checklist

- [ ] Replace `your-org` in `README.md` and `pyproject.toml` with the real GitHub owner
- [ ] CI is green on Linux and Windows
- [ ] Tag `v0.1.0` and draft release notes
- [ ] Optional: publish to PyPI (`python -m build`, `twine upload`)
