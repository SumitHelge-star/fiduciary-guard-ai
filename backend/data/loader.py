"""Data loading helpers for mock client profiles and market snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.models.schemas import ClientProfile

_DATA_DIR = Path(__file__).resolve().parent
_CLIENTS_FILE = _DATA_DIR / "mock_clients.json"
_MARKET_FILE = _DATA_DIR / "mock_market.json"


def load_all_clients() -> list[ClientProfile]:
    """Load and validate all client profiles from mock_clients.json."""
    raw_clients = json.loads(_CLIENTS_FILE.read_text(encoding="utf-8"))
    return [ClientProfile.model_validate(item) for item in raw_clients]


def load_client(client_id: str) -> ClientProfile:
    """Load and validate a single client profile by client_id.

    Raises:
        ValueError: If no client with the given client_id exists.
    """
    for client in load_all_clients():
        if client.client_id == client_id:
            return client
    raise ValueError(f"Client '{client_id}' not found in mock_clients.json")


def load_market_snapshot() -> dict[str, Any]:
    """Load the mock market snapshot containing prices, proxy ETFs, and macro news."""
    return json.loads(_MARKET_FILE.read_text(encoding="utf-8"))
