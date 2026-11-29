"""Shared test setup: load tools/plonk-release as a module (it has no .py ending, it's a command)."""
import importlib.machinery
import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL_PATH = ROOT / "tools" / "plonk-release"
VECTORS = ROOT / "tests" / "vectors"


def _load_tool():
    loader = importlib.machinery.SourceFileLoader("plonk_release", str(TOOL_PATH))
    spec = importlib.util.spec_from_loader("plonk_release", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def tool():
    return _load_tool()


@pytest.fixture(scope="session")
def vectors():
    return VECTORS


@pytest.fixture
def run(tool):
    """Run the tool like the command line does: run("verify", "--manifest", ...) -> exit code."""
    def _run(*argv):
        return tool.main([str(a) for a in argv])
    return _run
