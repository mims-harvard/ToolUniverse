"""Ensembl overlap tools must surface the substance of a variation feature.

Both overlap handlers selected a uniform feature row (id, coordinates,
biotype, source, ...) and dropped the fields that distinguish one overlapping
variant from another: `consequence_type`, `alleles` and `clinical_significance`.
A caller asking for feature_type 'variation' -- which the gene-overlap
description explicitly promises ("...variants...") -- got back a variant with no
allele and no consequence, reported as success. These keys are absent on
structural features (gene/transcript/exon), so they are attached only when the
feature carries them.

Measured live against
https://rest.ensembl.org/overlap/region/homo_sapiens/17:7661779-7687550?feature=variation
-- variation features carry consequence_type (e.g. 'intergenic_variant') and
alleles (e.g. ['AGAG', 'AG']); gene features carry neither.

All assertions run against a synthetic Ensembl payload -- no network.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse
from tooluniverse.ensembl_overlap_tool import EnsemblOverlapTool

pytestmark = pytest.mark.unit

CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (
            Path(tooluniverse.__file__).parent / "data" / "ensembl_overlap_tools.json"
        ).read_text()
    )
}

GENE_FEATURE = {
    "feature_type": "gene",
    "id": "ENSG00000141510",
    "start": 7661779,
    "end": 7687546,
    "strand": -1,
    "seq_region_name": "17",
    "biotype": "protein_coding",
    "source": "ensembl_havana",
    "external_name": "TP53",
    "description": "tumor protein p53",
}
VARIATION_FEATURE = {
    "feature_type": "variation",
    "id": "rs28934578",
    "start": 7673776,
    "end": 7673776,
    "strand": 1,
    "seq_region_name": "17",
    "source": "dbSNP",
    "consequence_type": "missense_variant",
    "alleles": ["G", "A"],
    "clinical_significance": ["pathogenic"],
}


def _run(endpoint, arguments):
    cfgname = (
        "Ensembl_get_region_features"
        if endpoint == "region"
        else "Ensembl_get_gene_overlapping_features"
    )
    tool = EnsemblOverlapTool({"name": cfgname, "fields": {"endpoint": endpoint}})

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return [GENE_FEATURE, VARIATION_FEATURE]

    with patch(
        "tooluniverse.ensembl_overlap_tool.requests.get",
        return_value=_Response(),
    ):
        result = tool.run(arguments)
    assert result["status"] == "success"
    return {f["id"]: f for f in result["data"]["features"]}


def test_region_variation_feature_carries_consequence_alleles_and_significance():
    feats = _run("region", {"region": "17:7661779-7687550", "feature_types": "variation,gene"})
    var = feats["rs28934578"]
    assert var["consequence_type"] == "missense_variant"
    assert var["alleles"] == ["G", "A"]
    assert var["clinical_significance"] == ["pathogenic"]


def test_gene_feature_does_not_get_variation_fields():
    feats = _run("region", {"region": "17:7661779-7687550", "feature_types": "variation,gene"})
    gene = feats["ENSG00000141510"]
    assert "consequence_type" not in gene
    assert "alleles" not in gene
    assert "clinical_significance" not in gene


def test_gene_id_handler_also_surfaces_variation_fields():
    feats = _run("gene_id", {"gene_id": "ENSG00000141510", "feature_types": "variation"})
    var = feats["rs28934578"]
    assert var["consequence_type"] == "missense_variant"
    assert var["alleles"] == ["G", "A"]
    assert var["clinical_significance"] == ["pathogenic"]


def test_both_configs_declare_the_variation_fields():
    for name in ("Ensembl_get_region_features", "Ensembl_get_gene_overlapping_features"):
        for branch in CONFIGS[name]["return_schema"]["oneOf"]:
            feats = branch.get("properties", {}).get("features")
            if feats:
                props = feats["items"]["properties"]
                assert "consequence_type" in props
                assert "alleles" in props
                assert "clinical_significance" in props
