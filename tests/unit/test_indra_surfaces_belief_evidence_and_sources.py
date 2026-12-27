"""INDRA wrappers dropped the fields that let a caller weigh a mined claim.

Measured live against https://db.indra.bio on 2026-12-12, before the fix:

    INDRA_get_statements      every statement carried `evidence_shown` (<= the
                              ev_limit, default 2) and nothing else about its
                              support. The response's `belief_scores[hash]`
                              (TP53's top Phosphorylation: 0.855),
                              `evidence_counts[hash]` (the same statement's true
                              25846 evidences) and `source_counts[hash]`
                              (reach 37, sparser 17888, ...) were all dropped,
                              so the confidence, the undisclosed evidence cap
                              and the provenance were invisible.
    INDRA_get_evidence_count  queried with limit=1 and returned that single
                              statement's evidence count as "total evidence for
                              the agent" -- 25846 for TP53, whose real total is
                              in the hundreds of thousands. A confidently wrong
                              number with nothing saying it covered one
                              statement.
    INDRA_get_statement_by_hash
                              dropped `belief` and `source_counts`, and each
                              evidence item dropped `text_refs` (DOI, PMCID),
                              so an evidence without a PMID could not be cited.

These are source-anchored guards: each asserts the fix's read is present and
that the field is declared in the return_schema. The field names and the reads
were confirmed absent from the parent commit, so the guard is red before the
fix.
"""

import json
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"


def _source() -> str:
    return (SRC / "indra_tool.py").read_text()


def _config() -> list:
    return json.loads((SRC / "data" / "indra_tools.json").read_text())


def _tool(name: str) -> dict:
    for cfg in _config():
        if cfg.get("name") == name:
            return cfg
    raise AssertionError(f"tool {name} not found")


def _props(name: str) -> dict:
    return _tool(name)["return_schema"]["properties"]["data"]["properties"]


def test_get_statements_surfaces_belief_evidence_total_and_source_counts():
    source = _source()
    # belief: the aggregated confidence, dropped on every statement before.
    assert '"belief": stmt.get("belief", belief_scores.get(hash_key))' in source
    # evidence_total: the true per-statement count, exposing the ev_limit cap.
    assert 'entry["evidence_total"] = evidence_counts.get(hash_key)' in source
    # source_counts: which readers/databases support the statement.
    assert 'stmt_sources = source_counts.get(hash_key) or {}' in source
    assert 'entry["source_counts"] = {src: n for src, n in stmt_sources.items() if n}' in source
    # the silent text cut is now disclosed per evidence item.
    assert '"text_truncated": len(ev_text) > 300' in source

    item_props = _props("INDRA_get_statements")["statements"]["items"]["properties"]
    for field in ("belief", "evidence_total", "source_counts"):
        assert field in item_props, f"statements schema missing {field}"


def test_get_evidence_count_discloses_that_the_total_is_partial():
    source = _source()
    # The misleading limit=1 "total" is replaced by a disclosed probe.
    assert "probe_limit = 2" in source
    assert 'covers_all = statements_returned < probe_limit' in source
    assert '"covers_all_statements": covers_all' in source

    props = _props("INDRA_get_evidence_count")
    for field in ("statements_counted", "covers_all_statements", "note"):
        assert field in props, f"evidence_count schema missing {field}"


def test_get_statement_by_hash_surfaces_belief_sources_and_text_refs():
    source = _source()
    assert '"belief": stmt.get("belief"),' in source
    assert 'source_counts = data.get("source_counts", {}).get(stmt_hash) or {}' in source
    # DOI/PMCID provenance per evidence item.
    assert '"text_refs": ev.get("text_refs", {}),' in source

    props = _props("INDRA_get_statement_by_hash")
    for field in ("belief", "source_counts"):
        assert field in props, f"statement_by_hash schema missing {field}"
