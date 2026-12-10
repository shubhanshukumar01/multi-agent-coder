"""Prompt templates.

Built-in prompts live in ``agentcoder/prompts/*.md``. Set ``prompts_dir`` in the config to a
folder with files of the same name to override any of them without touching the code.
Templates use ``$variable`` placeholders (``string.Template``) so JSON examples need no escaping.
"""

from __future__ import annotations

from pathlib import Path
from string import Template
from typing import Any

from .config import PACKAGE_DIR


class PromptLibrary:
    def __init__(self, custom_dir: str | None = None) -> None:
        self.dirs: list[Path] = []
        if custom_dir:
            self.dirs.append(Path(custom_dir).expanduser())
        self.dirs.append(PACKAGE_DIR / "prompts")

    def get(self, name: str, **variables: Any) -> str:
        for directory in self.dirs:
            path = directory / f"{name}.md"
            if path.exists():
                template = Template(path.read_text(encoding="utf-8"))
                return template.safe_substitute({key: str(value) for key, value in variables.items()}).strip()
        raise FileNotFoundError(f"Prompt template '{name}.md' not found in {', '.join(map(str, self.dirs))}")
