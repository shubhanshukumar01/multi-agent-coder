"""Command-line interface.

    agentcoder serve                      start the web UI
    agentcoder run brd.pdf --ui streamlit run headless in the terminal
    agentcoder models --provider ollama   list available models
    agentcoder pull qwen2.5-coder:7b      install an Ollama model
    agentcoder init                       write an agentcoder.yaml to customize
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__
from .config import PACKAGE_DIR, ConfigStore, ModelChoice, load_env_file

COLORS = {"supervisor": "35", "code_search": "36", "coder": "34", "tester": "32", "reviewer": "95", "human": "33"}


def _color(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


def _config(args: argparse.Namespace) -> ConfigStore:
    return ConfigStore(getattr(args, "config", None), data_dir=getattr(args, "data_dir", None))


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server import create_app

    config = _config(args)
    host = args.host or config.settings.server.host
    port = args.port or config.settings.server.port
    url = f"http://{'localhost' if host in {'127.0.0.1', '0.0.0.0'} else host}:{port}"
    print(f"\n  Multi-Agent Coder {__version__}\n  Open {url}\n  Data: {config.data_dir}\n")
    if args.open:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(config), host=host, port=port, log_level="warning")
    return 0


def _ask_terminal(request: Any) -> dict[str, Any]:
    print()
    print(_color(f"  ● {request.title}", "33"))
    if request.message:
        print(f"    {request.message}")
    if request.kind == "questions":
        answers = {}
        for question in request.questions:
            print(f"\n    {question.question}")
            for index, option in enumerate(question.options, start=1):
                print(f"      {index}. {option}")
            raw = input("    Your answer (number, text, or Enter to let the agents decide): ").strip()
            if raw.isdigit() and 1 <= int(raw) <= len(question.options):
                raw = question.options[int(raw) - 1]
            answers[question.id] = raw
        return {"answers": answers}
    if request.kind == "merge_approval":
        stats = request.details.get("stats") or {}
        print(f"    {stats.get('files', 0)} files, +{stats.get('additions', 0)} -{stats.get('deletions', 0)}")
        for issue in request.details.get("open_issues") or []:
            print(_color(f"    open issue: {issue[:200]}", "31"))
    choice = input("    [a]pprove, [c]hange (with feedback), [r]eject: ").strip().lower()
    if choice.startswith("r"):
        return {"decision": "reject"}
    if choice.startswith("c"):
        return {"decision": "changes", "comment": input("    What should change? ").strip()}
    return {"decision": "approve", "comment": input("    Comment for the record (optional): ").strip()}


def _auto_answer(request: Any) -> dict[str, Any]:
    if request.kind == "questions":
        return {"answers": {}}
    return {"decision": "approve"}


async def _headless(args: argparse.Namespace) -> int:
    from .runs import RunManager
    from .state import RunOptions

    config = _config(args)
    manager = RunManager(config)
    path = Path(args.brd)
    choice = None
    if args.provider or args.model:
        default = config.settings.default_model
        choice = ModelChoice(provider=args.provider or default.provider, model=args.model or default.model)
    options = RunOptions(project_name=args.name or "", ui=args.ui, notes=args.notes or "", model=choice,
                         seed_path=args.existing)
    questions: asyncio.Queue[Any] = asyncio.Queue()
    run = await manager.create(
        brd_filename=path.name, brd_bytes=path.read_bytes(), options=options,
        responder=_auto_answer if args.yes else (lambda request: questions.put_nowait(request)),
    )
    history, live = run.bus.subscribe()
    print(f"\n  Run {run.state.run_id} · {run.state.model_label}\n")

    async def ask_loop() -> None:
        while True:
            request = await questions.get()
            response = await asyncio.to_thread(_ask_terminal, request)
            run.human.answer(request.id, response)

    async def print_loop() -> None:
        while True:
            event = await live.get()
            if event is None:
                return
            kind, agent, data = event["type"], event.get("agent") or "", event["data"]
            if kind == "agent.log":
                label = _color(f"{agent:<12}", COLORS.get(agent, "37"))
                print(f"  {label} {data.get('message', '')}")
            elif kind == "file.changed" and args.verbose:
                print(f"  {'':<12} {data['action']} {data['path']} (+{data['additions']} -{data['deletions']})")

    workers = [asyncio.create_task(ask_loop()), asyncio.create_task(print_loop())]
    try:
        await run.task  # type: ignore[misc]
    finally:
        await asyncio.sleep(0.1)
        for worker in workers:
            worker.cancel()
    state = run.state
    print()
    if state.status == "completed":
        print(_color(f"  ✓ Done. Your tool is in {state.output_path}", "32"))
        return 0
    print(_color(f"  Run ended: {state.status}. {state.error}", "31"))
    return 1


def cmd_run(args: argparse.Namespace) -> int:
    if not Path(args.brd).exists():
        print(f"BRD not found: {args.brd}", file=sys.stderr)
        return 2
    try:
        return asyncio.run(_headless(args))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def cmd_models(args: argparse.Namespace) -> int:
    from .llm import LLMError, create_provider

    config = _config(args)
    name = args.provider or config.settings.default_model.provider
    provider = create_provider(name, config.provider_settings(name))
    try:
        models = asyncio.run(provider.list_models())
    except LLMError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    for model in models:
        extra = f"  {model.get('parameter_size', '')}" if model.get("parameter_size") else ""
        print(f"{model['id']}{extra}")
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    from .llm import OllamaProvider, create_provider

    config = _config(args)
    provider = create_provider("ollama", config.provider_settings("ollama"))
    assert isinstance(provider, OllamaProvider)

    async def pull() -> int:
        async for progress in provider.pull(args.model):
            if progress.get("error"):
                print(f"\nError: {progress['error']}", file=sys.stderr)
                return 1
            total, done = progress.get("total"), progress.get("completed")
            pct = f" {done * 100 // total}%" if total and done else ""
            print(f"\r  {progress.get('status', '')}{pct}".ljust(70), end="", flush=True)
        print(f"\n  Installed {args.model}")
        return 0

    return asyncio.run(pull())


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    if target.exists() and not args.force:
        print(f"{target} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    text = (PACKAGE_DIR / "default_config.yaml").read_text(encoding="utf-8")
    text = text.replace(
        "# Do not edit this file. Copy agentcoder.example.yaml to ./agentcoder.yaml (or point\n"
        "# $AGENTCODER_CONFIG at a file) and override only what you need.",
        "# Project configuration. Delete anything you don't change so the defaults keep applying.",
    )
    target.write_text(text, encoding="utf-8")
    print(f"Wrote {target}. Edit it to customize models, agents and workflow.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcoder", description="Multi-agent coding assistant: BRD -> working Python tool")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="path to an agentcoder.yaml")
    parser.add_argument("--data-dir", help="where runs and settings are stored (default ~/.agentcoder)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the web UI")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--open", action="store_true", help="open the browser")
    serve.set_defaults(func=cmd_serve)

    run = sub.add_parser("run", help="run headless in the terminal")
    run.add_argument("brd", help="BRD file (.md, .txt, .pdf, .docx)")
    run.add_argument("--name", help="project name")
    run.add_argument("--ui", choices=["none", "streamlit", "gradio", "fastapi"], default="none")
    run.add_argument("--notes", help="extra guidance for the agents")
    run.add_argument("--provider", help="ollama | openai | anthropic | gemini | grok | mock | <custom>")
    run.add_argument("--model")
    run.add_argument("--existing", help="folder with existing code to extend")
    run.add_argument("--yes", "-y", action="store_true", help="don't ask: let agents decide and auto-approve")
    run.add_argument("--verbose", "-v", action="store_true")
    run.set_defaults(func=cmd_run)

    models = sub.add_parser("models", help="list models for a provider")
    models.add_argument("--provider")
    models.set_defaults(func=cmd_models)

    pull = sub.add_parser("pull", help="install an Ollama model")
    pull.add_argument("model")
    pull.set_defaults(func=cmd_pull)

    init = sub.add_parser("init", help="write a config file to customize")
    init.add_argument("path", nargs="?", default="agentcoder.yaml")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (OSError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    load_env_file(Path.cwd() / ".env")
    return int(args.func(args) or 0)
