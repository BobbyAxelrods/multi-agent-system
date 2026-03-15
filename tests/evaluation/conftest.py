"""
pytest configuration for evalset-based agent evaluation.

Usage:
    pytest tests/evaluation/ -v
    pytest tests/evaluation/test_selected_evalsets.py --evalsets guardrail,product_info -v
"""

import json
import os
from pathlib import Path

import pytest


EVALSETS_DIR = Path(__file__).parent / "evalsets"
TEST_CONFIG_PATH = Path(__file__).parent.parent / "data" / "test_config.json"


def pytest_addoption(parser):
    parser.addoption(
        "--evalsets",
        action="store",
        default=None,
        help="Comma-separated list of evalset names to run (without .evalset.json). "
             "Example: --evalsets guardrail,product_info",
    )


def load_evalset(name: str) -> list[dict]:
    path = EVALSETS_DIR / f"{name}.evalset.json"
    if not path.exists():
        raise FileNotFoundError(f"Evalset not found: {path}")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("eval_set", data) if isinstance(data, dict) else data


def load_test_config() -> dict:
    if TEST_CONFIG_PATH.exists():
        with open(TEST_CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def get_all_evalset_names() -> list[str]:
    return [p.stem.replace(".evalset", "") for p in EVALSETS_DIR.glob("*.evalset.json")]


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "evalset(name): mark test as belonging to a named evalset",
    )
