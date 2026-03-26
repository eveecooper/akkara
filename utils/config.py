"""
utils/config.py — Centralized config read/write
All cogs use these helpers instead of doing raw file I/O.
Config is a single config.json with top-level sections per feature.
"""

import json
import os

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config.json")

DEFAULT_CONFIG = {
    "reaction_roles": {},
    "auto_vc": {},
    "dynamic_vc": {},
    "user_prefs": {},
}


def load() -> dict:
    """Load config from disk, initializing file if missing."""
    if not os.path.exists(CONFIG_PATH):
        write(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()
    with open(CONFIG_PATH, "r") as f:
        return json.load(f)


def write(data: dict) -> None:
    """Write config to disk."""
    with open(CONFIG_PATH, "w") as f:
        json.dump(data, f, indent=2)


def get_section(section: str) -> dict:
    """Return a top-level section of config."""
    return load().get(section, {})


def update_section(section: str, data: dict) -> None:
    """Overwrite a top-level section and persist."""
    full = load()
    full[section] = data
    write(full)