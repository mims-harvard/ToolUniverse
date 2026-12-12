from unittest.mock import MagicMock, patch

from tooluniverse.medgen_tool import MedGenTool


def _tool(operation):
    return MedGenTool(
        {"name": f"MedGen_{operation}", "fields": {"operation": operation}}
    )


def test_search_forwards_retstart_and_exposes_continuation():
    search_response = MagicMock()
    search_response.json.return_value = {
        "esearchresult": {"idlist": ["4", "5", "6"], "count": "100"}
    }
    summary_response = MagicMock()
    summary_response.json.return_value = {
        "result": {
            str(i): {"title": f"Condition {i}", "conceptmeta": ""} for i in (4, 5, 6)
        }
    }
    tool = _tool("search")

    with patch.object(
        tool, "_ncbi_get", side_effect=[search_response, summary_response]
    ) as get:
        result = tool.run({"query": "cancer", "max_results": 3, "start": 3})

    assert get.call_args_list[0].args[1]["retstart"] == 3
    assert result["data"]["total_count"] == 100
    assert result["data"]["next_start"] == 6


def test_condition_preserves_feature_after_old_thirty_item_cutoff():
    features = "".join(
        f'<ClinicalFeature CUI="C{i}" SDUI="HP:{i:07d}">'
        f"<Name>Feature {i}</Name><Definition>Definition {i}</Definition>"
        "</ClinicalFeature>"
        for i in range(31)
    )
    response = MagicMock()
    response.json.return_value = {
        "result": {
            "41393": {
                "title": "Cystic fibrosis",
                "conceptid": "C0010674",
                "conceptmeta": features,
            }
        }
    }
    tool = _tool("get_condition")

    with patch.object(tool, "_ncbi_get", return_value=response):
        result = tool.run({"uid": "41393"})

    assert result["data"]["clinical_feature_count"] == 31
    assert len(result["data"]["clinical_features"]) == 31
    assert result["data"]["clinical_features"][30]["name"] == "Feature 30"


# A MedGen conceptmeta <Names> block as NCBI sends it: one concept, its term in
# every source vocabulary MedGen aggregates, each with that source's own id.
# The real cross-reference is SDUI (MeSH D003550, ORDO Orphanet_586, MONDO
# MONDO:0009061); SNOMED CT and NCI omit SDUI and carry it in SCUI. CODE holds a
# UMLS atom id (AN...) for some sources and is not a usable xref. SCUI also
# leaks a shared GTR concept id (GTRT...) onto the ORDO/MONDO atoms.
_NAMES_BLOCK = (
    "<Names>"
    '<Name SDUI="D003550" SCUI="M0005551" CODE="D003550" SAB="MSH" TTY="MH">'
    "Cystic Fibrosis</Name>"
    '<Name SDUI="219700" CODE="219700" SAB="OMIM" TTY="PT">CYSTIC FIBROSIS</Name>'
    '<Name SDUI="602421" CODE="602421" SAB="OMIM" TTY="PHENO">CF, MODIFIER</Name>'
    '<Name CODE="190905008" SCUI="190905008" SAB="SNOMEDCT_US" TTY="PT">'
    "Cystic fibrosis</Name>"
    '<Name CODE="C2975" SCUI="C2975" SAB="NCI" TTY="PT">Cystic Fibrosis</Name>'
    '<Name SDUI="Orphanet_586" CODE="AN0468605" SCUI="GTRT000001695" SAB="ORDO" '
    'TTY="PT">Cystic fibrosis</Name>'
    '<Name SDUI="MONDO:0009061" CODE="MONDO_0009061" SCUI="GTRT000001695" '
    'SAB="MONDO" TTY="PT">cystic fibrosis</Name>'
    '<Name SDUI="MONDO:0009061" CODE="AN1599834" SCUI="GTRT000001695" '
    'SAB="MONDO" TTY="SYN">CF</Name>'
    "</Names>"
)

_GENE_BLOCK = (
    "<AssociatedGenes>"
    '<Gene gene_id="1080" chromosome="7" cytogen_loc="7q31.2">CFTR</Gene>'
    "</AssociatedGenes>"
)


def _condition_response(conceptmeta, definition=""):
    response = MagicMock()
    response.json.return_value = {
        "result": {
            "41393": {
                "title": "Cystic fibrosis",
                "conceptid": "C0010674",
                "definition": {"value": definition},
                "conceptmeta": conceptmeta,
            }
        }
    }
    return response


def test_get_condition_surfaces_source_cross_references():
    """Each entry is a vocabulary MedGen's own description promises to map to,
    and the id that reaches the caller, keyed by the attribute it is read from.

    - SNOMEDCT_US 190905008 : the SNOMED CT concept id, from SCUI (no SDUI). The
      tool description says it maps conditions to "SNOMED CT identifiers"; the
      synonym extraction dropped it, returning only the bare label.
    - ORDO Orphanet_586     : the Orphanet code, from SDUI. CODE here is a UMLS
      atom id (AN0468605), so reading CODE would have produced junk.
    - MONDO MONDO:0009061   : from SDUI, de-duplicated across its two names.
    - MSH D003550 / OMIM / NCI C2975 : the remaining aggregated vocabularies.
    The GTR concept id (GTRT000001695) leaked into ORDO/MONDO SCUI must NOT
    appear under those sources.
    """
    tool = _tool("get_condition")
    with patch.object(
        tool, "_ncbi_get", return_value=_condition_response(_NAMES_BLOCK + _GENE_BLOCK)
    ):
        xrefs = tool.run({"uid": "41393"})["data"]["cross_references"]

    assert xrefs["SNOMEDCT_US"] == ["190905008"]
    assert xrefs["ORDO"] == ["Orphanet_586"]
    assert xrefs["MONDO"] == ["MONDO:0009061"]
    assert xrefs["MSH"] == ["D003550"]
    assert sorted(xrefs["OMIM"]) == ["219700", "602421"]
    assert xrefs["NCI"] == ["C2975"]
    # The shared GTR concept id must not be attached to ORDO or MONDO.
    assert "GTRT000001695" not in xrefs.get("ORDO", [])
    assert "GTRT000001695" not in xrefs.get("MONDO", [])


def test_associated_genes_carry_chromosome_and_cytogenetic_location():
    """The <Gene> element states where the gene sits; the old two-group regex
    kept only id and symbol and dropped the location (CFTR -> 7q31.2)."""
    tool = _tool("get_condition")
    with patch.object(
        tool, "_ncbi_get", return_value=_condition_response(_NAMES_BLOCK + _GENE_BLOCK)
    ):
        genes = tool.run({"uid": "41393"})["data"]["associated_genes"]

    assert genes == [
        {
            "gene_id": "1080",
            "symbol": "CFTR",
            "chromosome": "7",
            "cytogenetic_location": "7q31.2",
        }
    ]


def test_long_clinical_feature_definition_is_not_silently_truncated():
    """A single HPO definition over 300 chars used to be cut mid-text with no
    marker; it is now returned whole."""
    long_def = "A. " * 150  # 450 chars
    feature = (
        '<ClinicalFeature CUI="C1" SDUI="HP:0000001">'
        f"<Name>Long feature</Name><Definition>{long_def}</Definition>"
        "</ClinicalFeature>"
    )
    tool = _tool("get_condition")
    with patch.object(
        tool, "_ncbi_get", return_value=_condition_response(feature)
    ):
        features = tool.run({"uid": "41393"})["data"]["clinical_features"]

    assert features[0]["definition"] == long_def
    assert len(features[0]["definition"]) == 450


def test_search_discloses_definition_truncation():
    """Search rows cap the definition at 500 chars; the cut is now flagged with
    definition_truncated and the full length, instead of ending silently."""
    long_def = "x" * 600
    search_response = MagicMock()
    search_response.json.return_value = {
        "esearchresult": {"idlist": ["41393"], "count": "1"}
    }
    summary_response = MagicMock()
    summary_response.json.return_value = {
        "result": {
            "41393": {
                "title": "Cystic fibrosis",
                "conceptid": "C0010674",
                "definition": {"value": long_def},
                "conceptmeta": "",
            }
        }
    }
    tool = _tool("search")
    with patch.object(
        tool, "_ncbi_get", side_effect=[search_response, summary_response]
    ):
        condition = tool.run({"query": "cystic fibrosis"})["data"]["conditions"][0]

    assert len(condition["definition"]) == 500
    assert condition["definition_truncated"] is True
    assert condition["definition_full_length"] == 600
