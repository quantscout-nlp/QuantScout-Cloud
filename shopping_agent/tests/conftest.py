import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shopping_agent import load_config  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    c = load_config(Path(__file__).resolve().parent.parent / "config.yaml")
    c.root = tmp_path  # outputs, history and logs land in a temp folder
    return c
