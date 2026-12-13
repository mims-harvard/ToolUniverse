"""STRING_get_functional_annotations dropped per-annotation coverage.

The STRING ``/functional_annotation`` endpoint answers, for every annotation,
``ratio_in_set`` (the fraction of the queried gene set that carries the term --
its coverage) and ``preferredNames`` (the STRING preferred symbols the input
identifiers resolved to). Measured live for ``TP53`` on 2026-12-12 the raw
record carried both, yet the wrapper's per-annotation dict kept only term,
description, number_of_genes and input_genes. ratio_in_set is the substance of
a functional-annotation record -- without it a term covering one gene of a set
and a term covering all of them are indistinguishable -- and the sibling
``STRING_get_enrichment`` already surfaces preferredNames. Both were dropped in
silence.

The fix reads both keys into every annotation and documents them in the
``annotations`` return_schema. This guard is RED on origin/main (the reads and
the schema text are absent) and GREEN after.
"""

import json
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"


def _source(module):
    path = SRC / module
    assert path.is_file(), f"{module} is not in src/tooluniverse"
    return path.read_text()


def _config(tool_name):
    payload = json.loads((SRC / "data" / "string_ext_tools.json").read_text())
    for cfg in payload:
        if cfg.get("name") == tool_name:
            return cfg
    raise AssertionError(f"{tool_name} is not in the catalogue")


def test_functional_annotation_reads_ratio_in_set_and_preferred_names():
    source = _source("string_ext_tool.py")
    assert 'ann.get("ratio_in_set")' in source, "ratio_in_set is not read"
    assert 'ann.get("preferredNames"' in source, "preferredNames is not read"


def test_functional_annotation_schema_documents_the_coverage_fields():
    schema = json.dumps(
        _config("STRING_get_functional_annotations").get("return_schema")
    )
    assert "ratio_in_set" in schema
    assert "preferred_names" in schema
