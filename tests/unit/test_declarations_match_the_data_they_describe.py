"""Declarations the data contradicts, measured one at a time and recorded.

The weekly sweep has reported thirteen tool families as `schema_error` on
2026-11-09, -16 and -23 without naming a cause: the call succeeds, the reply
comes back, and the reply does not validate against the `return_schema` the
tool ships. Reproduced against main on 2026-11-28 with
`scripts/test_all_tools.py --pattern <family>`, every one had a concrete and
different reason. They fall into three kinds.

**A declaration narrower than the data.** Thirteen positions declared one JSON type
and the upstream returned another -- `null` inside a list of strings (BMRB
citations, MGI and ZFIN pubmed_publications, miRBase's per-xref gene), a bare
string where an object was declared (DOAJ subjects, NCBI E-utilities'
translationstack, which writes 'AND' between the term objects, PRIDE
sampleAttributes), a bare dbId integer where an object reference was declared
(two Reactome positions) and a header row where a row object was declared (SGD
phenotype_summary.strains). Each is widened to exactly what was observed and
nothing more, the way #916 required: the measurement is in the position's own
description with its date.

**A `not` that rejects the shapes its own branch admits.** `{"not":
{"required": ["error"]}}` reads as "must not carry an error", but `required`
is vacuously true for anything that is not an object, so `not` makes every
array, null and scalar invalid. Three branches declared a type that includes
`array` -- or no type at all -- and then excluded it this way, so no array
reply could ever validate. `IUCN_get_conservation_status` and three Pharos
tools already pin `"type": "object"` inside the `not`, which is the correct
idiom and the reason the class is three and not seven.

**A required pair that one reply in two cannot have.**
`RNAcentral_get_xrefs_and_pubs` fetches xrefs and publications separately and,
by design, reports success when at least one answered -- `partial_errors`
names the one that did not, and that leg's key is absent. Requiring both made
every partial reply fail its own schema.

The ChEMBL projection case is in
`test_a_projection_cannot_leave_a_required_field.py`.

Negative controls (2026-11-28): narrowing any of the ten positions back fails
`test_a_widened_position_still_covers_what_was_measured`; removing `"type":
"object"` from any of the three `not` guards fails
`test_no_branch_excludes_an_error_in_a_way_that_excludes_everything`.
"""

import json
import pathlib

import jsonschema
import pytest

pytestmark = pytest.mark.unit

DATA = pathlib.Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

# tool -> (path inside return_schema, the type the upstream was seen to return)
MEASURED = {
    "BMRB_search_by_keyword": (
        ["oneOf", 0, "items", "properties", "citations", "items"],
        "null",
    ),
    "MGI_get_phenotypes": (
        ["items", "properties", "pubmed_publications", "items"],
        "null",
    ),
    "ZFIN_get_gene_phenotypes": (
        ["oneOf", 0, "items", "properties", "pubmed_publications", "items"],
        "null",
    ),
    "miRBase_get_mirna_xrefs": (
        ["oneOf", 0, "properties", "cross_references", "items", "properties", "gene"],
        "null",
    ),
    "DOAJ_search_articles": (["items", "properties", "subjects", "items"], "string"),
    "NCBIGene_search": (
        [
            "oneOf",
            0,
            "properties",
            "esearchresult",
            "properties",
            "translationstack",
            "items",
        ],
        "string",
    ),
    "PRIDE_search_proteomics": (
        ["items", "properties", "sampleAttributes", "items"],
        "string",
    ),
    "Reactome_get_pathway": (
        [
            "properties",
            "orthologousEvent",
            "items",
            "properties",
            "inferredFrom",
            "items",
        ],
        "integer",
    ),
    "Reactome_list_top_pathways": (
        ["items", "properties", "species", "items"],
        "integer",
    ),
    "SGD_get_gene": (
        [
            "oneOf",
            0,
            "properties",
            "phenotype_summary",
            "properties",
            "strains",
            "items",
        ],
        "array",
    ),
}

# jsonschema reports ONE error per validation, so the first mismatch at a tool
# hides the next. These three only appeared once the ones above were widened,
# and the sweep was repeated until the count stopped moving -- PRIDE went
# 1 -> 1 -> 1 -> 0 across three passes. Each is recorded the same way.
MEASURED.update(
    {
        "PRIDE_search_proteomics.references": (
            ["items", "properties", "references", "items"],
            "string",
        ),
        "PRIDE_search_proteomics.experimentTypes": (
            ["items", "properties", "experimentTypes", "items"],
            "string",
        ),
        "Reactome_get_pathway.eventOf": (
            ["properties", "hasEvent", "items", "properties", "eventOf", "items"],
            "integer",
        ),
    }
)

SAMPLES = {
    "array": [],
    "null": None,
    "string": "x",
    "number": 1.5,
    "integer": 1,
    "boolean": True,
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


_BY_NAME = {c["name"]: (f, c) for f, c in _configs()}


def _at(schema, path):
    node = schema
    for segment in path:
        if isinstance(node, dict):
            if segment not in node:
                return None
            node = node[segment]
        elif isinstance(node, list):
            if not isinstance(segment, int) or segment >= len(node):
                return None
            node = node[segment]
        else:
            return None
    return node


@pytest.mark.parametrize("tool", sorted(MEASURED))
def test_a_widened_position_still_covers_what_was_measured(tool):
    """Narrowing one of these back makes the tool's own examples invalid again."""
    name = tool.split(".")[0]
    assert name in _BY_NAME, f"{name} is gone; if renamed, update this record"
    _, config = _BY_NAME[name]
    path, seen = MEASURED[tool]
    node = _at(config.get("return_schema") or {}, path)
    assert isinstance(node, dict), (
        f"{name} no longer declares anything at {path}. The position WAS "
        "declared, too narrowly; dropping the declaration is not the fix."
    )
    declared = node.get("type")
    kinds = {declared} if isinstance(declared, str) else set(declared or [])
    assert seen in kinds or (seen == "integer" and "number" in kinds), (
        f"{name} declares {sorted(kinds)} at "
        f"{'/'.join(str(s) for s in path)}, and {seen} was measured there on "
        "2026-11-28 from the tool's own test_examples. Re-measure before "
        "narrowing it."
    )


@pytest.mark.parametrize("tool", sorted(MEASURED))
def test_the_measurement_is_written_down_beside_the_declaration(tool):
    """A widened type with no reason beside it is indistinguishable from a guess."""
    _, config = _BY_NAME[tool.split(".")[0]]
    path, _ = MEASURED[tool]
    node = _at(config["return_schema"], path)
    assert "Measured 2026-11-28" in (node.get("description") or ""), (
        f"{tool} {path} carries no record of the measurement that widened it"
    )


def test_no_branch_excludes_an_error_in_a_way_that_excludes_everything():
    """The gate for `not: {required: [...]}` without `type: object`.

    `required` is vacuously true for a non-object, so the bare form turns
    "must not carry an error" into "must be an object that has no error" --
    and every array, null or scalar the branch's own `type` admits becomes
    invalid.
    """
    offenders = []
    for filename, config in _configs():
        schema = config.get("return_schema")
        if not isinstance(schema, dict):
            continue
        branches = schema.get("oneOf") or schema.get("anyOf") or [schema]
        if not isinstance(branches, list):
            continue
        for index, branch in enumerate(branches):
            if not isinstance(branch, dict):
                continue
            guard = branch.get("not")
            if not (
                isinstance(guard, dict) and isinstance(guard.get("required"), list)
            ):
                continue
            declared = branch.get("type")
            kinds = (
                {declared}
                if isinstance(declared, str)
                else set(declared or []) or set(SAMPLES)
            )
            admitted = kinds & set(SAMPLES)
            if not admitted:
                continue
            validator = jsonschema.Draft7Validator(branch)
            rejected = sorted(k for k in admitted if not validator.is_valid(SAMPLES[k]))
            if rejected:
                offenders.append(
                    f"{config['name']} ({filename}) branch {index} declares "
                    f"{sorted(kinds)} but its `not` rejects {rejected}"
                )
    assert not offenders, "\n".join(offenders) + (
        '\n\nPin `"type": "object"` inside the `not`, as '
        "IUCN_get_conservation_status and the Pharos tools do."
    )


def test_rnacentral_still_tells_a_failure_from_a_result():
    """Dropping `required` is only half of it.

    `required: ["xrefs", "publications"]` was also the only thing keeping the
    success branch from matching the framework's error envelope. Removing it
    made the schema match on both branches, which
    `test_oneof_branches_tell_an_error_from_a_result` and
    `test_return_schemas_accept_the_framework_error_envelope` both caught in
    CI. `not` does that job instead, with `type: object` pinned -- the same
    idiom applied to LipidMaps, MetaboLights and RGD above.

    Measured 2026-11-28 against the live reply: the real payload and a
    publications-only partial each match branch 0 alone, and the error
    envelope matches branch 1 alone.
    """
    _, config = _BY_NAME["RNAcentral_get_xrefs_and_pubs"]
    branches = config["return_schema"]["oneOf"]
    guard = branches[0].get("not")
    assert guard == {"type": "object", "required": ["error"]}, guard
    envelope = {"status": "error", "error": "upstream returned HTTP 500"}
    matched = [
        index
        for index, branch in enumerate(branches)
        if jsonschema.Draft7Validator(branch).is_valid(envelope)
    ]
    assert matched == [1], matched


def test_rnacentral_does_not_require_a_leg_that_can_be_missing():
    """Success means at least one leg answered; `partial_errors` names the rest."""
    _, config = _BY_NAME["RNAcentral_get_xrefs_and_pubs"]
    branch = config["return_schema"]["oneOf"][0]
    assert "required" not in branch, (
        "xrefs and publications are fetched separately and the tool reports "
        "success when either answered, so neither can be required"
    )
    description = branch.get("description", "")
    assert "partial_errors" in description, description


def test_an_error_branch_still_rejects_a_healthy_reply():
    """Widening the guard must not make the error branch match everything."""
    for tool in (
        "LipidMaps_get_compound_by_xref",
        "metabolights_get_reference_compound",
        "RGD_resolve_symbol_or_region",
    ):
        _, config = _BY_NAME[tool]
        branch = config["return_schema"]["oneOf"][0]
        validator = jsonschema.Draft7Validator(branch)
        assert validator.is_valid([{"a": 1}]), f"{tool} still rejects an array"
        assert not validator.is_valid({"error": "upstream said no"}), (
            f"{tool} would now accept an error payload as a success"
        )
