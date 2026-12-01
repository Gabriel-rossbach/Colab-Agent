# pytest fixtures for colab-agent-fleet tests
import json
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def valid_plan():
    with (FIXTURES_DIR / "valid_plan.json").open() as f:
        return json.load(f)


@pytest.fixture
def invalid_plan_dupes():
    with (FIXTURES_DIR / "invalid_plan_dupes.json").open() as f:
        return json.load(f)


@pytest.fixture
def invalid_plan_distribution():
    with (FIXTURES_DIR / "invalid_plan_distribution.json").open() as f:
        return json.load(f)