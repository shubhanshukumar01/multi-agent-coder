"""Shared test helpers (imported by the test modules; pytest puts tests/ on sys.path)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentcoder.config import ConfigStore

REPO_ROOT = Path(__file__).resolve().parent.parent

SALES_BRD = """# Regional Sales Summary

The finance team totals weekly sales per region by hand.

## Requirements
- Load the weekly sales CSV export (columns: date, region, amount)
- Total the amount per region and count the orders
- Export format for the summary: TBD.
"""

CLEAR_BRD = SALES_BRD.replace("Export format for the summary: TBD.", "Export the summary as CSV.")


def make_config(tmp_path: Path, **overrides: Any) -> ConfigStore:
    """A config that uses the offline Demo provider and keeps everything inside tmp_path."""
    base: dict[str, Any] = {
        "default_model": {"provider": "mock", "model": "demo"},
        "output_dir": str(tmp_path / "output"),
        "testing": {"isolation": "current"},
        "providers": {"mock": {"options": {"delay": 0}}},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = {**base[key], **value}
        else:
            base[key] = value
    return ConfigStore(data_dir=tmp_path / "data", overrides=base)


def approve_all(request: Any) -> dict[str, Any]:
    """Automatic responder: pick the first option for every question and approve everything."""
    if request.kind == "questions":
        return {"answers": {q.id: (q.options[0] if q.options else "Use your judgment") for q in request.questions}}
    return {"decision": "approve"}
