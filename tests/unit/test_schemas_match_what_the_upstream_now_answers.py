"""Shapes the live services answer today that the declared schemas refused.

The weekly tool health check (run 52238880971, 2026-12-28) reported ten
categories as ``schema_error`` or with a schema mismatch beside their network
failures. Every one of them reproduced from a second network, so none is the
runner's address: each is a declared ``return_schema`` that no longer matches
what the upstream returns, or a wrapper that passes an upstream sentinel
straight through to a caller the schema promised a number or a list.

Each case below is the exact value measured from the live service, with the
query that produced it. Each fails on the unfixed tree.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

from tooluniverse.immport_tool import ImmPortTool
from tooluniverse.medlineplus_tool import MedlinePlusRESTTool
from tooluniverse.orphanet_tool import OrphanetTool
from tooluniverse.pharos_tool import PharosTool
from tooluniverse.pheweb_phewas_tool import PheWebPheWASTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"


def _config(filename, name):
    tools = json.loads((DATA / filename).read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def _schema(filename, name):
    return _config(filename, name)["return_schema"]


def _json_response(body, status=200):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


# --- schema-only: the declaration was narrower than the service -------------


def test_foldseek_taxonomy_id_may_be_a_number():
    """Foldseek answers taxId as an integer, e.g. 3965 on a 1CRN search."""
    payload = {
        "query": "1CRN",
        "ticket_id": "UBeH",
        "alignments": [
            {
                "target": "AF-P01541-F1-model_v6",
                "database": "afdb50",
                "e_value": 2.168e-05,
                "taxonomy_id": 3965,
                "taxonomy_name": "Conus textile",
            }
        ],
    }
    jsonschema.validate(payload, _schema("foldseek_tools.json", "Foldseek_search_structure"))


def test_cpic_implications_may_be_a_sentence_without_a_gene_key():
    """CPIC answers `implications` as a map keyed by gene for most rows and as
    a bare sentence for others -- 471 of 2,000 recommendations measured, the
    whole HLA-B/abacavir guideline (100421) among them."""
    schema = _schema("cpic_tools.json", "CPIC_get_recommendations")
    sentence = {
        "guideline_id": 100421,
        "recommendations": [
            {
                "guidelineid": 100421,
                "drugid": "RxNorm:190521",
                "implications": "Significantly increased risk of abacavir hypersensitivity",
                "drugrecommendation": "Abacavir is not recommended",
                "classification": "Strong",
            }
        ]
    }
    keyed = json.loads(json.dumps(sentence))
    keyed["recommendations"][0]["implications"] = {
        "CYP2D6": "Greatly reduced O-desmethyltramadol formation"
    }
    jsonschema.validate(sentence, schema)
    jsonschema.validate(keyed, schema)


def test_myvariant_pathogenicity_accepts_several_records_for_one_rsid():
    """An rsID is not always one genomic variant: rs45478192 is three
    (chr16:g.23635348A>C, A>T and A>G), and MyVariant answers a list."""
    schema = _schema("biothings_tools.json", "MyVariant_get_pathogenicity_scores")
    record = {"_id": "chr16:g.23635348A>C", "_version": 2, "cadd": {"phred": 28.0}}
    jsonschema.validate(record, schema)
    jsonschema.validate(
        [record, {"_id": "chr16:g.23635348A>T", "_version": 2}], schema
    )
    # The record shape is written out in both branches rather than shared
    # through `$defs`. Five corpus-wide walks lift a `oneOf` branch out of its
    # schema and check it alone, which leaves a `$ref` into the root `$defs`
    # pointing at nothing; the array branch has to carry the whole thing.
    assert "$defs" not in schema
    for branch in schema["oneOf"]:
        assert "$ref" not in json.dumps(branch)


@pytest.mark.parametrize(
    "tool_name",
    ["OpenNIH_funding_trend", "OpenNIH_funding_growth", "OpenNIH_activity_code_distribution"],
)
def test_opennih_provenance_carries_a_number_and_a_flag(tool_name):
    """provenance.current_fy is the fiscal year as an integer (2027) and
    partial_fy is a boolean; the declaration admitted only strings and nulls,
    so every healthy answer failed its own schema."""
    schema = _schema("opennih_tools.json", tool_name)
    provenance = {
        "source": "NIH ExPORTER/RePORTER via OpenNIH",
        "current_fy": 2027,
        "partial_fy": True,
        "ic_match_mode": None,
    }
    branch = next(
        b for b in schema["oneOf"] if "provenance" in (b.get("properties") or {})
    )
    jsonschema.validate(provenance, branch["properties"]["provenance"])


def test_opennih_activity_distribution_holds_a_per_code_map():
    """Each mechanism group carries counts AND by_activity_code, which is a map
    of records, not a number."""
    schema = _schema("opennih_tools.json", "OpenNIH_activity_code_distribution")
    branch = next(
        b for b in schema["oneOf"] if "distribution" in (b.get("properties") or {})
    )
    distribution = {
        "career": {
            "count": 233,
            "component_count": 0,
            "reported_grant_count": 233,
            "total_funding": 52509965,
            "by_activity_code": {
                "K08": {
                    "label": "Mentored Clinical Scientist Career Development Award",
                    "instrument": "grant",
                    "percentage": 1.94,
                    "grant_count": 233,
                }
            },
        }
    }
    jsonschema.validate(distribution, branch["properties"]["distribution"])


def test_opennih_fetch_metadata_holds_records_not_only_scalars():
    """metadata carries grant_links, grant_years, nih_record and provenance --
    records of their own, where only scalars were declared."""
    schema = _schema("opennih_tools.json", "OpenNIH_fetch")
    branch = next(
        b for b in schema["oneOf"] if "metadata" in (b.get("properties") or {})
    )
    metadata = {
        "core_project_num": "F31DC023096",
        "fiscal_year": 2026,
        "is_new_grant": True,
        "subproject_id": None,
        "grant_links": {
            "core_project_num": "F31DC023096",
            "patents": [],
            "clinical_studies": [],
        },
    }
    jsonschema.validate(metadata, branch["properties"]["metadata"])


# --- wrapper: an upstream sentinel reached the caller unchanged ------------


def test_orphanet_prevalence_mean_value_is_a_string_when_orphadata_sends_null():
    """Orphadata sends ValMoy as an explicit null on records it has no mean
    for -- 1 of the 59 prevalence records of ORPHA:558 -- and ``get(key, "")``
    does not cover an explicit null, so None reached the caller."""
    body = {
        "data": {
            "results": {
                "Prevalence": [
                    {
                        "PrevalenceType": "Point prevalence",
                        "PrevalenceClass": "1-9 / 100 000",
                        "PrevalenceGeographic": "Worldwide",
                        "PrevalenceQualification": "Value and class",
                        "ValMoy": None,
                        "Source": "11389160[PMID]",
                        "PrevalenceValidationStatus": "Validated",
                    }
                ]
            }
        }
    }
    with patch(
        "tooluniverse.orphanet_tool.requests.get", return_value=_json_response(body)
    ):
        out = OrphanetTool({"name": "t"}).run(
            {"operation": "get_epidemiology", "orpha_code": "558"}
        )
    assert out["status"] == "success"
    assert out["data"]["prevalences"][0]["mean_value"] == ""
    jsonschema.validate(
        out["data"], _schema("orphanet_tools.json", "Orphanet_get_epidemiology")
    )


def test_pheweb_blank_imputation_quality_is_read_as_absent():
    """BioBank Japan writes a statistic it does not have as an empty string:
    ``"r2": ""`` on 71 of the 322 phenotypes of 10:114758349:C:T. An agent that
    filters or sorts on r2 cannot compare a string."""
    body = {
        "phenos": [
            {
                "phenocode": "T2D",
                "phenostring": "Type 2 diabetes",
                "pval": 1e-9,
                "af": 0.2,
                "r2": "",
            }
        ]
    }
    tool = PheWebPheWASTool(
        {
            "name": "BioBankJapan_phewas_by_variant",
            "type": "PheWebPheWASTool",
            "fields": {"biobank": "bbj"},
            "parameter": {"type": "object", "properties": {}},
        }
    )
    with patch.object(tool, "_get", return_value=_json_response(body)):
        out = tool.run({"variant": "10:114758349:C:T"})
    assert out["data"]["associations"][0]["r2"] is None
    jsonschema.validate(
        out["data"],
        _schema("pheweb_phewas_tools.json", "BioBankJapan_phewas_by_variant"),
    )


def test_pharos_activity_without_a_citation_carries_an_empty_publication_list():
    """Pharos answers ``pubs: null`` for a bioactivity it has no citation for,
    where the schema promises an array, so a loop over pubs got None."""
    activity = {
        "type": "IC50",
        "moa": None,
        "value": 9.54,
        "reference": None,
        "pubs": None,
    }
    target_ligands = {
        "target": {
            "sym": "EGFR",
            "tdl": "Tclin",
            "fam": "Kinase",
            "ligandCounts": [{"name": "ligand", "value": 1}],
            "ligands": [
                {
                    "ligid": "4UXS9UGRZQTR",
                    "name": "staurosporine",
                    "isdrug": False,
                    "synonyms": [],
                    "activities": [dict(activity)],
                }
            ],
        }
    }
    ligand_targets = {
        "ligand": {
            "name": "staurosporine",
            "isdrug": False,
            "smiles": "C",
            "targetCount": 1,
            "activities": [
                {**activity, "target": {"sym": "EGFR", "tdl": "Tclin", "fam": "Kinase"}}
            ],
        }
    }

    def _graphql(data):
        return _json_response({"data": data})

    with patch(
        "tooluniverse.pharos_tool.requests.post", return_value=_graphql(target_ligands)
    ):
        out = PharosTool(
            {"name": "x", "type": "PharosTool", "fields": {"operation": "get_target_ligands"}}
        ).run({"gene": "EGFR", "top": 3})
    assert out["data"]["ligands"][0]["activities"][0]["pubs"] == []
    jsonschema.validate(
        out["data"], _schema("pharos_tools.json", "Pharos_get_target_ligands")
    )

    with patch(
        "tooluniverse.pharos_tool.requests.post", return_value=_graphql(ligand_targets)
    ):
        out = PharosTool(
            {"name": "x", "type": "PharosTool", "fields": {"operation": "get_ligand_targets"}}
        ).run({"ligid": "staurosporine"})
    assert out["data"]["activities"][0]["pubs"] == []
    jsonschema.validate(
        out["data"], _schema("pharos_tools.json", "Pharos_get_ligand_targets")
    )


def test_immport_undisclosed_demographics_are_an_empty_distribution(monkeypatch):
    """ImmPort writes a multi-valued field it has no value for as a one-element
    list holding null -- race, gender and ethnicity on SDY1/2/3 -- and the null
    reached the caller as a member of a distribution it is not a member of."""
    body = {
        "hits": {
            "total": {"value": 1},
            "hits": [
                {
                    "_source": {
                        "study_accession": "SDY1",
                        "brief_title": "A study",
                        "gender": [None],
                        "race": [None],
                        "ethnicity": [None],
                        "arm_name": ["Donors", None],
                        "arm_accession": ["ARM1", "ARM2"],
                    }
                }
            ],
        }
    }
    monkeypatch.setattr(
        "tooluniverse.immport_tool.requests.get",
        lambda url, **kwargs: _json_response(body),
    )
    study = ImmPortTool({"fields": {"operation": "search_studies"}}).run(
        {"query": "x", "limit": 1}
    )["data"][0]
    assert study["race"] == []
    assert study["gender"] == []
    assert study["ethnicity"] == []
    # A list that mixes real values with nulls is left alone: arm_names and
    # arm_accessions are positional against each other, and dropping an element
    # from one would shift it against the other.
    assert study["arm_names"] == ["Donors", None]
    assert study["arm_accessions"] == ["ARM1", "ARM2"]


def test_oxo_is_not_filed_as_a_retired_api():
    """OxO answers again. The broken_apis record said EBI had retired it,
    while the sweep was calling it successfully and failing only on its
    schema, and the record's own instruction is to remove it if EBI restores
    the service."""
    broken = (
        Path(__file__).parent.parent.parent
        / "src"
        / "tooluniverse"
        / "data"
        / "broken_apis"
    )
    assert not list(broken.glob("oxo*.json"))
    baseline = (
        Path(__file__).parent.parent.parent
        / ".github"
        / "known_failing_categories.txt"
    ).read_text(encoding="utf-8")
    bare = [
        line.split("#")[0].strip()
        for line in baseline.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert "oxo" not in bare


def test_oxo_schema_describes_the_payload_and_not_the_envelope():
    """OxO's schema declared {data, metadata} but not `status`, so the
    envelope detector treated it as a payload schema, unwrapped `data` and
    checked the mappings against a schema that only ever described envelopes
    -- every healthy answer reported "not valid under any of the given
    schemas". The schema now describes `data`, as everywhere else here."""
    body = {
        "_embedded": {
            "searchResults": [
                {
                    "queryId": "HP:0001250",
                    "label": "Seizure",
                    "mappingResponseList": [
                        {
                            "curie": "MESH:D004827",
                            "label": "Epilepsy",
                            "targetPrefix": "MESH",
                            "distance": 1,
                            "sourcePrefixes": ["HP"],
                        }
                    ],
                }
            ]
        }
    }
    from tooluniverse.oxo_tool import OxOTool

    with patch(
        "tooluniverse.oxo_tool.requests.get", return_value=_json_response(body)
    ):
        out = OxOTool({"name": "t", "fields": {"endpoint": "get_mappings"}}).run(
            {"term_id": "HP:0001250"}
        )
    assert out["status"] == "success"
    schema = _schema("oxo_tools.json", "OxO_get_ontology_mappings")
    jsonschema.validate(out["data"], schema)
    # And it is the payload the schema names, not the envelope around it: a
    # branch declaring `data` is what sent the checker down the wrong path.
    declared = [set((b.get("properties") or {})) for b in schema["oneOf"]]
    assert any("query_id" in keys for keys in declared)
    assert not any("data" in keys for keys in declared)


def test_medlineplus_site_organization_is_always_a_list():
    """A linked page can name co-publishers, and MedlinePlus then repeats
    <organization> -- 5 of the 624 sites in one "diabetes" answer. Passed
    through, the field was a string on most rows and a list on those."""
    one = MedlinePlusRESTTool._health_topic_links(
        {"site": {"@title": "A", "@url": "https://x", "organization": "RSNA"}}
    )
    two = MedlinePlusRESTTool._health_topic_links(
        {
            "site": {
                "@title": "B",
                "@url": "https://y",
                "organization": [
                    "Radiological Society of North America",
                    "American College of Radiology",
                ],
            }
        }
    )
    assert one["sites"][0]["organization"] == ["RSNA"]
    assert two["sites"][0]["organization"] == [
        "Radiological Society of North America",
        "American College of Radiology",
    ]
    schema = _schema("medlineplus_tools.json", "MedlinePlus_search_topics_by_keyword")
    site_schema = schema["properties"]["topics"]["items"]["properties"]["sites"]
    jsonschema.validate(two["sites"], site_schema)


def test_the_oxo_payload_branch_cannot_also_be_an_error():
    """Describing the payload instead of the envelope is only half of it.

    The envelope schema these two carried had nothing `required`, so lifting
    its `properties.data` out as the payload branch produced a branch that
    `{"status": "error", "error": ...}` satisfied as well -- `oneOf` then
    matches twice and rejects the error the tool actually sends. Measured on
    DOID:9352 and HP:0001250 (2026-12-28), the payload always carries these
    keys, so declaring them is both true and what separates the branches.
    """
    for name, keys in (
        ("OxO_get_ontology_mappings", {"query_id", "total_mappings", "mappings"}),
        ("OxO_search_ontology_mappings", {"queries", "results"}),
    ):
        schema = _schema("oxo_tools.json", name)
        payload, failure = schema["oneOf"][0], schema["oneOf"][1]
        assert keys <= set(payload["required"])
        envelope = {"status": "error", "error": "upstream said no"}
        assert jsonschema.Draft7Validator(payload).iter_errors(envelope), (
            f"{name}: an error envelope still satisfies the payload branch"
        )
        assert not list(jsonschema.Draft7Validator(failure).iter_errors(envelope))
