# Security

## What to know before you run it

- **Generated code runs on your machine.** The Tester installs the generated project's requirements and runs its tests. Each run has its own workspace and (by default) its own virtualenv, but this is not a sandbox. Use a VM or container for untrusted BRDs, and review the code before using it in production.
- **No authentication.** The server listens on `127.0.0.1` by default. Don't bind it to `0.0.0.0` unless it sits behind an authenticating reverse proxy.
- **API keys** are stored in `<data_dir>/secrets.json` (default `~/.agentcoder`) or read from environment variables. The API never returns them; the UI only shows the last four characters. Protect the data directory like any credentials file.
- **Your BRD and code are sent to the model provider you choose.** Use Ollama or your company gateway for confidential material.
- **Workspace safety:** agents can only write inside the run's workspace; absolute paths, `..` and `.git` are rejected.

## Reporting a vulnerability

Please report security issues privately through GitHub's "Report a vulnerability" (Security tab) rather than a public issue. Include steps to reproduce and the impact. We aim to respond within a week.
