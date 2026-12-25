"""Regression tests for the content-addressed AST discovery cache.

The cache in ``tooluniverse.tool_registry`` skips re-parsing every tool file on
each import. These tests pin the property that makes it safe: a cache hit is
byte-for-byte equivalent to running the scan, and any change to the files, or
any cache problem, falls back to a fresh scan.
"""

import json

import pytest

import tooluniverse
import tooluniverse.tool_registry as tr


def _pkg_path():
    return tooluniverse.__path__[0]


@pytest.fixture(scope="module")
def uncached_scan():
    """The real scan of the package, run once: it parses every tool file."""
    return tr._discover_from_ast()


def test_cached_discovery_matches_uncached_scan(uncached_scan):
    """The cache (miss then hit) returns exactly the uncached scan result."""
    direct = uncached_scan

    # Miss path writes the cache; hit path reads it back. Both must equal the
    # scan, down to key/value identity (same tool names -> same modules).
    miss = tr._discover_from_ast_cached()
    hit = tr._discover_from_ast_cached()

    assert miss == direct
    assert hit == direct
    assert direct, "AST discovery unexpectedly found no tools"


def test_build_lazy_registry_identical_with_and_without_cache(
    monkeypatch, uncached_scan
):
    """The full registry is identical whether or not the cache is consulted."""
    tr._lazy_registry.clear()
    tr._discovered_plugin_names.clear()
    with_cache = tr.build_lazy_registry()

    monkeypatch.setattr(tr, "_AST_CACHE_DISABLED", True)
    # What the real scan returned; the last test runs it again on this path.
    monkeypatch.setattr(tr, "_discover_from_ast", lambda: dict(uncached_scan))
    tr._lazy_registry.clear()
    tr._discovered_plugin_names.clear()
    without_cache = tr.build_lazy_registry()

    assert with_cache == without_cache

    # Leave the module registry in a populated, cache-consistent state.
    tr._lazy_registry.clear()
    tr._discovered_plugin_names.clear()
    tr.build_lazy_registry()


def test_candidate_iterator_honours_exclusions(tmp_path):
    """Excluded directories and skip-listed filenames are never yielded."""
    (tmp_path / "bar_tool.py").write_text("class BarTool: pass\n", encoding="utf-8")
    (tmp_path / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "setup.py").write_text("", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    excluded = tmp_path / "tools"
    excluded.mkdir()
    (excluded / "hidden_tool.py").write_text("class Hidden: pass\n", encoding="utf-8")

    found = {
        tr.os.path.basename(p) for p in tr._iter_ast_candidate_files(str(tmp_path))
    }
    assert found == {"bar_tool.py"}


def test_fingerprint_changes_on_edit_add_and_remove(tmp_path):
    """The fingerprint tracks content, additions and deletions; else it is stable."""
    f = tmp_path / "alpha_tool.py"
    f.write_text("class AlphaTool: pass\n", encoding="utf-8")

    fp1 = tr._ast_cache_fingerprint(str(tmp_path))
    assert fp1 is not None
    # Stable when nothing changes.
    assert tr._ast_cache_fingerprint(str(tmp_path)) == fp1

    # Editing a byte changes it.
    f.write_text("class AlphaTool:  pass\n", encoding="utf-8")
    fp2 = tr._ast_cache_fingerprint(str(tmp_path))
    assert fp2 != fp1

    # Adding a file changes it.
    (tmp_path / "beta_tool.py").write_text("class BetaTool: pass\n", encoding="utf-8")
    fp3 = tr._ast_cache_fingerprint(str(tmp_path))
    assert fp3 not in (fp1, fp2)

    # Removing it returns to the prior fingerprint.
    (tmp_path / "beta_tool.py").unlink()
    assert tr._ast_cache_fingerprint(str(tmp_path)) == fp2


def test_cache_roundtrip_and_fingerprint_mismatch(tmp_path, monkeypatch):
    """A stored mapping loads only under its own fingerprint."""
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "cache"))
    pkg = str(tmp_path / "pkg")
    mapping = {"FooTool": "foo_tool", "BarTool": "pkg.bar_tool"}

    assert tr._load_ast_cache(pkg, "fp-a") is None  # nothing written yet
    tr._store_ast_cache(pkg, "fp-a", mapping)

    assert tr._load_ast_cache(pkg, "fp-a") == mapping
    assert tr._load_ast_cache(pkg, "fp-b") is None  # fingerprint mismatch -> miss


def test_corrupt_cache_file_is_ignored(tmp_path, monkeypatch):
    """A garbage or malformed cache file is treated as a miss, not trusted."""
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "cache"))
    pkg = str(tmp_path / "pkg")

    path = tr._ast_cache_file(pkg)
    tr.os.makedirs(tr.os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{ not valid json")
    assert tr._load_ast_cache(pkg, "fp") is None

    # Well-formed JSON but non-string mapping values must also be rejected.
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"fingerprint": "fp", "mapping": {"X": 123}}, fh)
    assert tr._load_ast_cache(pkg, "fp") is None


def test_disabled_env_still_returns_correct_mapping(monkeypatch, uncached_scan):
    """With the cache disabled, discovery still returns the scan result."""
    monkeypatch.setattr(tr, "_AST_CACHE_DISABLED", True)
    assert tr._discover_from_ast_cached() == uncached_scan
