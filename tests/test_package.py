import importlib

import pytest


@pytest.mark.parametrize(
    "name",
    ["ingest", "index", "llm", "agent", "verify", "eval", "serve"],
)
def test_subpackage_imports(name):
    importlib.import_module(f"labellens.{name}")
