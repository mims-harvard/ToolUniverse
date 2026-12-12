"""EnsemblVar_get_variant_consequences must surface the full variant record.

The tool's description promises "detailed variant information including
consequence type, ... the full variant record with all known synonyms, mapped
positions, ancestral allele, and minor allele data". Three pieces were silently
dropped while the call reported success:

* `ancestral_allele` was read from `data["ancestral_allele"]`, a key Ensembl
  does NOT publish at the top level of a variation record -- it lives on each
  genomic mapping. So the promised ancestral allele was null on every call,
  although the value ("C" for rs429358) was present on the mapping.
* `var_class` ("SNP", "insertion", ...) -- the variant's class, a core
  descriptor of "the full variant record" -- was never selected.
* `ambiguity` (the IUPAC code, "Y" for rs429358) was never selected.
* Each mapping dropped `coord_system` and its own `ancestral_allele`.

Measured live against
https://rest.ensembl.org/variation/human/rs429358?content-type=application/json
-- top level carries var_class="SNP", ambiguity="Y", NO ancestral_allele;
mappings[0] carries coord_system="chromosome", ancestral_allele="C".

All assertions run against a synthetic Ensembl payload -- no network.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse
from tooluniverse.ensembl_variation_ext_tool import EnsemblVariationExtTool

pytestmark = pytest.mark.unit

CONFIG = next(
    c
    for c in json.loads(
        (
            Path(tooluniverse.__file__).parent
            / "data"
            / "ensembl_variation_ext_tools.json"
        ).read_text()
    )
    if c["name"] == "EnsemblVar_get_variant_consequences"
)

# Mirrors the real rs429358 record: the top level carries var_class and
# ambiguity but NO ancestral_allele; the ancestral allele and coord_system are
# only on the mapping.
PAYLOAD = {
    "name": "rs429358",
    "source": "dbSNP",
    "most_severe_consequence": "missense_variant",
    "var_class": "SNP",
    "ambiguity": "Y",
    "minor_allele": "C",
    "MAF": 0.1476,
    "synonyms": ["NM_000041.4:c.388T>C"],
    "evidence": ["Multiple_observations", "Frequency", "1000Genomes"],
    "clinical_significance": ["risk factor"],
    "mappings": [
        {
            "seq_region_name": "19",
            "start": 44908684,
            "end": 44908684,
            "allele_string": "T/C",
            "strand": 1,
            "assembly_name": "GRCh38",
            "coord_system": "chromosome",
            "ancestral_allele": "C",
        }
    ],
}


def _run(payload):
    tool = EnsemblVariationExtTool(
        {
            "name": "EnsemblVar_get_variant_consequences",
            "fields": {"endpoint": "variant_detail"},
        }
    )

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    with patch(
        "tooluniverse.ensembl_variation_ext_tool.requests.get",
        return_value=_Response(),
    ):
        result = tool.run({"variant_id": "rs429358"})
    assert result["status"] == "success"
    return result["data"]


def test_ancestral_allele_is_read_from_the_mapping_not_the_absent_top_level():
    data = _run(PAYLOAD)
    # Old behaviour read data["ancestral_allele"] (absent) -> None on every call.
    assert data["ancestral_allele"] == "C"


def test_var_class_and_ambiguity_are_surfaced():
    data = _run(PAYLOAD)
    assert data["var_class"] == "SNP"
    assert data["ambiguity"] == "Y"


def test_each_mapping_carries_coord_system_and_ancestral_allele():
    mapping = _run(PAYLOAD)["mappings"][0]
    assert mapping["coord_system"] == "chromosome"
    assert mapping["ancestral_allele"] == "C"


def test_config_return_schema_declares_the_new_fields():
    props = None
    for branch in CONFIG["return_schema"]["oneOf"]:
        if "var_class" in branch.get("properties", {}):
            props = branch["properties"]
    assert props is not None
    assert "var_class" in props
    assert "ambiguity" in props
    mapping_props = props["mappings"]["items"]["properties"]
    assert "coord_system" in mapping_props
    assert "ancestral_allele" in mapping_props


def test_existing_fields_are_unchanged():
    """Additive-safe: fields that already worked still carry their values."""
    data = _run(PAYLOAD)
    assert data["name"] == "rs429358"
    assert data["minor_allele"] == "C"
    assert data["MAF"] == 0.1476
    assert data["clinical_significance"] == ["risk factor"]
    assert data["mappings"][0]["allele_string"] == "T/C"
