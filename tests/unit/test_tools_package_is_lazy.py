"""`from tooluniverse.tools import X` loads X, not all 3,000 generated wrappers.

Each check runs in a fresh interpreter: what is already imported decides
whether a name is loaded, found, or shadowed by the submodule of the same name.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _run(code):
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-2000:]


def test_one_import_loads_one_wrapper():
    _run("""
import sys
from tooluniverse.tools import ArXiv_search_papers
assert type(ArXiv_search_papers).__name__ == "function"
loaded = [m for m in sys.modules if m.startswith("tooluniverse.tools.")]
assert sorted(loaded) == [
    "tooluniverse.tools.ArXiv_search_papers",
    "tooluniverse.tools._shared_client",
], len(loaded)
""")


def test_the_name_is_the_function_after_importing_the_submodule_first():
    _run("""
import sys
import tooluniverse.tools.ArXiv_search_papers
from tooluniverse import tools
from tooluniverse.tools import ArXiv_search_papers
module = sys.modules["tooluniverse.tools.ArXiv_search_papers"]
assert ArXiv_search_papers is module.ArXiv_search_papers
assert tools.ArXiv_search_papers is ArXiv_search_papers
""")


def test_dir_star_import_and_pickle():
    _run("""
import pickle
from tooluniverse import tools
assert set(tools.__all__) <= set(dir(tools))
star = {}
exec("from tooluniverse.tools import *", star)
assert set(tools.__all__) == set(star) - {"__builtins__"}
assert all(type(star[name]).__name__ == "function" for name in tools.__all__)
tool = tools.ArXiv_search_papers
assert pickle.loads(pickle.dumps(tool)) is tool
""")


def test_unknown_names_fail_as_for_any_module():
    _run("""
from tooluniverse import tools
try:
    tools.No_such_tool
except AttributeError as exc:
    assert str(exc) == "module 'tooluniverse.tools' has no attribute 'No_such_tool'"
else:
    raise SystemExit("no AttributeError")
try:
    from tooluniverse.tools import No_such_tool
except ImportError as exc:
    assert "No_such_tool" in str(exc)
else:
    raise SystemExit("no ImportError")
""")


def test_a_wrapper_without_its_function_is_an_import_error():
    """Not the module under the tool's name, which looks right and cannot be called."""
    _run("""
import sys, types
import tooluniverse.tools
name = "tooluniverse.tools.ArXiv_search_papers"
sys.modules[name] = types.ModuleType(name)
try:
    from tooluniverse.tools import ArXiv_search_papers
except ImportError as exc:
    assert name in str(exc)
else:
    raise SystemExit("no ImportError")
""")


def test_patching_a_tool_that_was_not_loaded_yet():
    _run("""
from unittest.mock import patch
from tooluniverse import tools
with patch("tooluniverse.tools.ArXiv_search_papers") as fake:
    from tooluniverse.tools import ArXiv_search_papers
    assert ArXiv_search_papers is fake is tools.ArXiv_search_papers
assert type(tools.ArXiv_search_papers).__name__ == "function"
""")


def test_threads_asking_at_once_get_the_same_function():
    _run("""
import threading
from concurrent.futures import ThreadPoolExecutor
from tooluniverse import tools
names = tools.__all__[2:42]
start = threading.Barrier(8)
def ask(_):
    start.wait()
    return [getattr(tools, name) for name in names]
with ThreadPoolExecutor(8) as pool:
    answers = list(pool.map(ask, range(8)))
for name, *tool in zip(names, *answers):
    assert type(tool[0]).__name__ == "function" and tool[0].__name__ == name
    assert all(t is tool[0] for t in tool)
""")
