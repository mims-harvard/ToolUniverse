"""SGD PTM sites must surface the modifying enzyme SGD records.

SGD's `posttranslational_details` row keeps the enzyme that carries out or
regulates each modification under `properties[].bioentity`, with the role it
plays (e.g. the kinase for a phosphosite) in `properties[].role`. The handler
instead read a top-level `modifier` key the API never sends, so `modifier` was
null on every site ever returned -- a field present and empty while the
catalysing enzyme, the thing that makes the site a curated fact, sat one level
down and was dropped.

Measured live against ACT1 before the fix: 80 sites, `modifier` null on all 80,
no path to the N-acetyltransferase NAT3 the first site's `properties` names.

These tests mock the HTTP layer so they assert the wrapper's handling of the
real SGD row shape without a network call. On origin/main both go red: the
behavioural test because `modifier` is None and `regulators` is absent, and the
source test because the handler never read `properties`.
"""

import json
from pathlib import Path

import tooluniverse.sgd_protein_tool as sgd_mod
from tooluniverse.sgd_protein_tool import SGDProteinTool

# One real-shaped SGD posttranslational_details row (ACT1's mono-N-acetylation
# site), trimmed to the keys that matter. The enzyme is under properties, and
# there is no top-level `modifier` key -- exactly as the live API answers.
_PTM_ROWS = [
    {
        "site_index": 1,
        "site_residue": "M",
        "type": "mono N-acetylated residue",
        "locus": {
            "display_name": "ACT1",
            "format_name": "YFL039C",
            "link": "/locus/S000001855",
        },
        "reference": {
            "display_name": "Caesar R, et al. (2006)",
            "pubmed_id": 16467477,
        },
        "source": {"display_name": "SGD"},
        "properties": [
            {
                "bioentity": {"display_name": "NAT3", "link": "/locus/S000006335"},
                "role": "Kinase",
                "note": None,
            }
        ],
    },
    {
        "site_index": 60,
        "site_residue": "S",
        "type": "phosphorylated residue",
        "locus": {
            "display_name": "ACT1",
            "format_name": "YFL039C",
            "link": "/locus/S000001855",
        },
        "reference": {"display_name": "Albuquerque CP, et al. (2008)"},
        "source": {"display_name": "SGD"},
        "properties": [],
    },
]

_DOMAIN_ROWS = [
    {
        "start": 5,
        "end": 120,
        "domain": {
            "display_name": "G3DSA:3.30.420.40",
            "link": "/domain/G3DSA:3.30.420.40",
            "count": 40,
            "description": "-",
        },
        "source": {"display_name": "Gene3D"},
        "locus": {
            "display_name": "ACT1",
            "format_name": "YFL039C",
            "link": "/locus/S000001855",
        },
    }
]


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _patch(monkeypatch, payload):
    monkeypatch.setattr(
        sgd_mod.requests, "get", lambda *a, **k: _FakeResp(payload)
    )


def test_ptm_modifier_and_regulators_carry_the_enzyme(monkeypatch):
    _patch(monkeypatch, _PTM_ROWS)
    tool = SGDProteinTool({"fields": {"endpoint": "posttranslational_details"}})
    out = tool.run({"locus": "ACT1"})
    assert out["status"] == "success"
    sites = out["data"]["sites"]
    assert len(sites) == 2

    first = sites[0]
    # The modifying enzyme the old handler reported as null.
    assert first["modifier"] == "NAT3"
    assert "regulators" in first, "the regulating enzyme list must be returned"
    assert first["regulators"] == [
        {
            "name": "NAT3",
            "link": "https://www.yeastgenome.org/locus/S000006335",
            "role": "Kinase",
            "note": None,
        }
    ]
    # A site SGD curates with no enzyme answers an empty list and a null
    # scalar -- a real answer, not a dropped field.
    assert sites[1]["modifier"] is None
    assert sites[1]["regulators"] == []


def test_domain_link_is_absolute(monkeypatch):
    _patch(monkeypatch, _DOMAIN_ROWS)
    tool = SGDProteinTool({"fields": {"endpoint": "protein_domain_details"}})
    out = tool.run({"locus": "ACT1"})
    link = out["data"]["domains"][0]["domain_link"]
    assert link == "https://www.yeastgenome.org/domain/G3DSA:3.30.420.40", (
        "SGD's domain.link is site-relative and must be made absolute"
    )


def test_ptm_handler_reads_properties_not_an_absent_key():
    source = Path(sgd_mod.__file__).read_text()
    assert 'row.get("properties")' in source, (
        "the enzyme lives in properties[].bioentity; the handler must read it"
    )
    assert '(row.get("modifier") or {}).get("display_name")' not in source, (
        "`modifier` was read from a top-level key SGD never sends, so it was "
        "null on every site"
    )


def test_ptm_return_schema_declares_regulators():
    cfg = json.loads(
        (
            Path(sgd_mod.__file__).parent / "data" / "sgd_protein_tools.json"
        ).read_text()
    )
    ptm = [t for t in cfg if t["name"] == "SGD_get_ptm_sites"][0]
    schema = json.dumps(ptm["return_schema"])
    assert '"regulators"' in schema, "regulators must be declared in the schema"
