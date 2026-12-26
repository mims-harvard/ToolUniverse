"""One tool's config from ``src/tooluniverse/data``, read from disk only once.

Many tests look a single tool up by name. Parsing JSON files until the name
turns up costs 0.05 to 0.15 s per look-up, and a file with a thousand look-ups
spent nearly all of its time there. Here the files are parsed once per process.
"""

from __future__ import annotations

import copy
import functools
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"


@functools.lru_cache(maxsize=None)
def _configs_by_name(directory: Path) -> dict:
    """``{name: config}`` for the ``*.json`` directly in ``directory``.

    The first file in sorted order wins, and a file that is not a readable list
    of configs is passed over, as in the look-ups this replaces.
    """
    found = {}
    for path in sorted(directory.glob("*.json")):
        try:
            payload = json.loads(path.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, list):
            continue
        for config in payload:
            if isinstance(config, dict) and isinstance(config.get("name"), str):
                found.setdefault(config["name"], config)
    return found


def tool_config(tool_name: str, *, remote: bool = False) -> dict:
    """A copy of the tool's config, so that no test can change it for another.

    ``remote=True`` also looks in ``data/remote_tools``, after ``data`` itself.
    """
    for directory in (DATA, DATA / "remote_tools") if remote else (DATA,):
        config = _configs_by_name(directory).get(tool_name)
        if config is not None:
            return copy.deepcopy(config)
    raise AssertionError(f"{tool_name} is not in the catalogue")
