"""A row field cannot be required when the caller can project it away.

`ChEMBL_search_assays`, `ChEMBL_get_target_assays` and `ChEMBL_search_targets`
take a `fields` parameter -- a projection, mapped to ChEMBL's own `only` query
parameter -- so a caller who passes it gets exactly the fields it names and
nothing else. All three declared every property of a row as required: 22, 22
and 8 names. No reply that used `fields` could satisfy that, and the tools'
own test_examples use it heavily.

Measured against main on 2026-11-28 with `scripts/test_all_tools.py --pattern
chembl`: 63 tests, 63 calls succeeded, and **21 of the results failed schema
validation** -- six of `ChEMBL_search_targets` ("'cross_references' is a
required property"), eight of `ChEMBL_get_target_assays` and seven of
`ChEMBL_search_assays` ("'aidx' is a required property"). The weekly sweep has
been recording that family as `schema_error` without naming the cause
(2026-11-09, -16, -23).

JSON Schema cannot make `required` conditional on an input parameter, so the
fix is to drop it and say in the row's description what the projection does.

The class was measured before it was fixed: 30 tools in the catalogue have both
a projection parameter and a `required` list somewhere in `return_schema`, and
in the other 27 every required name is an envelope key -- `error`, `total`,
`offset`, `count`, `entries` -- which a projection does not touch. This test
encodes that distinction rather than banning `required` outright.

Negative control (2026-11-28): restoring any one of the three `required` lists
fails `test_no_row_requires_a_field_its_tool_can_project_away`.
"""

import json
import pathlib

import pytest

pytestmark = pytest.mark.unit

DATA = pathlib.Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

# Parameter names that mean "return only these fields". Each was read in the
# catalogue; `fields`, `only`, `columns`, `projection` and `include_fields` are
# the spellings in use.
PROJECTION_PARAMS = {
    "fields",
    "only",
    "columns",
    "include_fields",
    "projection",
    "return_fields",
    "select",
}


def _configs():
    for path in sorted(DATA.rglob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(doc, list):
            continue
        for config in doc:
            if isinstance(config, dict) and "name" in config:
                yield path.name, config


def _projection_params(config):
    properties = ((config.get("parameter") or {}).get("properties")) or {}
    if not isinstance(properties, dict):
        return []
    return sorted(set(properties) & PROJECTION_PARAMS)


def _required_under_array_items(schema):
    """`required` lists on objects that are the elements of an array.

    An envelope key is required at the top of the reply, not inside a row, so
    this is what separates "the reply always has a total" from "every row
    always has an aidx".
    """
    found = []

    def walk(node, path, inside_items):
        if isinstance(node, dict):
            required = node.get("required")
            if inside_items and isinstance(required, list) and required:
                found.append((path, sorted(required)))
            for key, value in node.items():
                walk(value, path + [key], key == "items" or inside_items)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, path + [index], inside_items)

    walk(schema, [], False)
    return found


def _offenders():
    offenders = []
    for filename, config in _configs():
        params = _projection_params(config)
        if not params:
            continue
        schema = config.get("return_schema")
        if not isinstance(schema, dict):
            continue
        for path, required in _required_under_array_items(schema):
            offenders.append((filename, config["name"], params, path, required))
    return offenders


def test_no_row_requires_a_field_its_tool_can_project_away():
    """The gate. 21 of ChEMBL's 63 examples failed validation on this alone."""
    offenders = _offenders()
    assert not offenders, "\n".join(
        f"{name} ({filename}) takes {params} and requires "
        f"{required} at {'/'.join(str(s) for s in path)}"
        for filename, name, params, path, required in offenders
    )


@pytest.mark.parametrize(
    "tool",
    ["ChEMBL_search_targets", "ChEMBL_get_target_assays", "ChEMBL_search_assays"],
)
def test_the_three_measured_tools_still_take_a_projection(tool):
    """If `fields` ever goes away, `required` could come back -- say so here."""
    config = next(c for _, c in _configs() if c["name"] == tool)
    assert "fields" in _projection_params(config), (
        f"{tool} no longer takes a projection parameter; its row fields could "
        "be declared required again, and this test is the record of why they "
        "were not"
    )


@pytest.mark.parametrize(
    "tool",
    ["ChEMBL_search_targets", "ChEMBL_get_target_assays", "ChEMBL_search_assays"],
)
def test_the_row_says_its_properties_are_optional(tool):
    """Dropping `required` silently would leave the contract unstated."""
    config = next(c for _, c in _configs() if c["name"] == tool)
    data = config["return_schema"]["properties"]["data"]["properties"]
    key = "targets" if "targets" in data else "assays"
    items = data[key]["items"]
    assert "required" not in items
    description = items.get("description", "")
    assert "optional" in description.lower(), description
    assert "fields" in description, description


def test_an_envelope_key_may_still_be_required():
    """The 27 other projection tools are not the defect; none may be flagged."""
    names = {name for _, name, _, _, _ in _offenders()}
    assert not names
    # UniProt_search requires `total_results` at the top of a successful reply
    # and takes `fields`; a projection cannot remove it, so it stays required.
    config = next(c for _, c in _configs() if c["name"] == "UniProt_search")
    assert "fields" in _projection_params(config)
    assert json.dumps(config["return_schema"]).count('"required"') >= 1
