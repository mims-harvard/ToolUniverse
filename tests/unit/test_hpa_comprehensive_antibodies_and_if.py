"""Regression guard: HPA_get_comprehensive_gene_details_by_ensembl_id dropped
its antibody records, immunofluorescence images and curated subcellular
locations after HPA changed its single-gene XML schema.

The tool's description promises "antibody data" and is "the core tool for
retrieving all images (tissue immunohistochemistry, subcellular
immunofluorescence)". Three of its XML extractors were pinned to the old
schema and silently returned nothing of substance (confirmed live on TP53
ENSG00000141510 and EGFR ENSG00000146648):

1. `_extract_antibodies` scanned `<tissueExpression>` for an "antibody"
   attribute HPA does not use, found none, and emitted ONE fabricated record
   `{"antibody_id": "HPA_antibody", "applications": ["IHC", "IF"],
   "validation_status": "Available"}` -- a made-up accession with an invented
   applications list and validation status -- while the gene's real antibodies
   (6 for TP53, 17 for EGFR) are `<antibody id=...>` children of `<entry>`
   carrying HPA's accession, clonality, release version/date and RRID.

2. `_extract_if_images` looked under `<subcellularExpression>`, an element HPA
   retired; IF images now live under `<cellExpression technology="ICC/IF">`, so
   `if_images` was empty for every gene (TP53 has 5, EGFR 10).

3. `_extract_expression_summary` read the same retired element, so
   `subcellular_location` was always [] and `subcellular_expression_summary`
   always "" -- for a protein whose localisation HPA plainly publishes.

The fixture below is the current HPA XML shape. No network access is performed.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))


from tooluniverse.hpa_tool import HPAGetGenePageDetailsTool

pytestmark = pytest.mark.unit


# Current HPA single-gene XML: real <antibody id=...> records under <entry>,
# ICC/IF images and curated locations under <cellExpression>, and a structural
# <antibody name=...> mapping (NOT a gene antibody) that must be ignored.
_GENE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<proteinAtlas>
  <entry>
    <name>TP53</name>
    <antibody id="HPA051244" releaseVersion="12.0" releaseDate="2013-12-05" RRID="AB_2681403" clonality="pAb">
      <antigenSequence>KKGEPHHELPPGSTKRALPNNTSSSPQPKKKPLDGEYFTL</antigenSequence>
    </antibody>
    <antibody id="CAB002973" releaseVersion="1.2" releaseDate="2006-03-13" clonality="mAb"/>
    <cellExpression source="HPA" technology="ICC/IF">
      <summary>Mainly localized to the nucleoplasm. In addition localized to vesicles and cytosol.</summary>
      <image imageType="selected">
        <imageUrl>https://images.proteinatlas.org/51244/799_F7_2_selected.jpg</imageUrl>
      </image>
      <image imageType="sampleImage">
        <imageUrl>https://images.proteinatlas.org/51244/ignore_me.jpg</imageUrl>
      </image>
      <data>
        <location status="main" GOId="GO:0005654">nucleoplasm</location>
        <location status="additional" GOId="GO:0005829">cytosol</location>
        <location GOId="GO:0005654">nucleoplasm</location>
      </data>
    </cellExpression>
    <structure>
      <chain>
        <antibody name="HPA051244" start_position="291" end_position="379" identity_percent="100"/>
      </chain>
    </structure>
  </entry>
</proteinAtlas>
"""


def _parse():
    tool = HPAGetGenePageDetailsTool(
        {"name": "HPA_get_comprehensive_gene_details_by_ensembl_id", "fields": {}}
    )
    root = ET.fromstring(_GENE_XML)
    return tool._parse_gene_xml(root, "ENSG00000141510", True, True, True)


def test_real_antibody_records_replace_the_fabricated_placeholder():
    """Real <antibody id=...> records replace the fabricated placeholder."""
    antibodies = _parse()["antibodies"]
    ids = [a["antibody_id"] for a in antibodies]
    # Exactly the two <antibody id=...> entry children; the structural
    # <antibody name=...> mapping is not a gene antibody and is excluded.
    assert ids == ["HPA051244", "CAB002973"]
    assert "HPA_antibody" not in ids
    hpa = next(a for a in antibodies if a["antibody_id"] == "HPA051244")
    assert hpa["clonality"] == "pAb"
    assert hpa["release_version"] == "12.0"
    assert hpa["release_date"] == "2013-12-05"
    assert hpa["rrid"] == "AB_2681403"
    # The invented fields are gone from every record.
    for a in antibodies:
        assert "applications" not in a
        assert "validation_status" not in a


def test_if_images_are_read_from_cellexpression():
    """Selected ICC/IF images are read from <cellExpression>."""
    parsed = _parse()
    if_images = parsed["if_images"]
    # Only the selected ICC/IF image, not the sampleImage.
    assert len(if_images) == 1
    img = if_images[0]
    assert img["image_url"].endswith("799_F7_2_selected.jpg")
    assert img["image_type"] == "Immunofluorescence"
    assert "nucleoplasm" in img["subcellular_location"]
    assert parsed["summary"]["total_if_images"] == 1


def test_subcellular_location_carries_the_curated_annotations():
    """Curated main/additional subcellular locations are surfaced with GO ids."""
    summary = _parse()["expression_summary"]
    locs = summary["subcellular_location"]
    # Only the two status-bearing (curated) locations; the per-sample repeat
    # with no status is excluded.
    assert len(locs) == 2
    by_name = {loc["location"]: loc for loc in locs}
    assert by_name["nucleoplasm"]["status"] == "main"
    assert by_name["nucleoplasm"]["go_id"] == "GO:0005654"
    assert by_name["cytosol"]["status"] == "additional"
    assert "nucleoplasm" in summary["subcellular_expression_summary"]
