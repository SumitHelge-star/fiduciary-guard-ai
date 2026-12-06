"""Shared pytest configuration, isolation fixtures, and offline mock defaults."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("LLM_MODE", "mock")


@pytest.fixture(autouse=True)
def _isolated_checkpoint_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate LangGraph SqliteSaver checkpoint DB per test so thread IDs never collide."""
    monkeypatch.setenv("CHECKPOINT_DB_PATH", str(tmp_path / "test_checkpoints.db"))
