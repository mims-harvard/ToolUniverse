"""PharmGKB's variant search returned a variant with no gene and no position.

`PharmGKB_search_variants` asked ClinPGx for the `base` projection, which
carries neither `locations` nor `relatedGenes`. Measured live 2026-12-29
against the base URL the tool already uses:

    /data/variant?name=rs1065852&view=min   ->   109 bytes, 4 keys
    /data/variant?name=rs1065852&view=base  ->   334 bytes, 13 keys
    /data/variant?name=rs1065852&view=max   -> 5,904 bytes, 18 keys

so `{"query": "rs1065852"}` came back as 334 bytes of objCls / id / symbol /
name / changeClassification / clinicalSignificance / rarity -- no gene, no
chromosome, no position, no assembly, no HGVS -- while the tool's description
promised "associated gene info" and its return_schema declared a `location`
object and a `gene` object. Neither key exists anywhere in a PharmGKB variant
payload, under any projection, so both were declaring fields that could never
arrive.

`max` holds what was missing, and holds it on BOTH builds with each row
labelled by its own `assembly`:

    rs1065852  CYP2D6    GRCh38 chr22:42,130,692   GRCh37 chr22:42,526,694
    rs1799853  CYP2C9    GRCh38 chr10:94,942,290   GRCh37 chr10:96,702,047
    rs9923231  BCKDK,    GRCh38 chr16:31,096,368   GRCh37 chr16:31,107,689
               PRSS53,
               VKORC1

A position without its build is not a position: the two numbers for one
variant differ by ~400 kb, and nothing in the old answer could have told them
apart because neither was there.

There is no middle projection -- `&fields=locations,relatedGenes` is refused
with HTTP 400 -- so the repair is `view=max` for the Variant entity only. The
Gene entity's `base` view already carries chr / chrStartPosB37 /
chrStartPosB38 / buildVersion (confirmed live for CYP2D6), so widening that
one would cost payload for nothing.

Also covered: `PharmGKB_get_clinical_annotations` disclosed 7 of the 10 fields
its `min` listing drops. The key-by-key difference between
/data/summaryAnnotation?location.genes.symbol=CYP2C19 under `min` (106 KB, 77
records) and under `base` (629 KB, the same 77) is exactly ten fields; the
three that went unnamed were overrideLevel, objCls and
conflictingVariantAnnotationIds -- the last being the handle on evidence that
contradicts the annotation, populated for 3 of CYP2D6's 122 annotations
(PA166222341, PA166237901, PA166135140).
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.pharmgkb_tool import PharmGKBTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "pharmgkb_tools.json"
)


def _sequence(accession, name):
    return {"id": 1, "name": name, "resource": "RefSeq DNA", "resourceId": accession}


# rs1065852 as /data/variant?name=rs1065852&view=max returned it on 2026-12-29,
# with the synonym list cut to the four accessions it is asserted on and the
# contig locations cut to one. Every value below is verbatim.
RS1065852 = {
    "objCls": "Variant",
    "id": "PA166156062",
    "symbol": "rs1065852",
    "name": "rs1065852",
    "changeClassification": "Intronic",
    "clinicalSignificance": "drug-response",
    "type": "SNP",
    "relatedGenes": [
        {
            "objCls": "Gene",
            "id": "PA128",
            "symbol": "CYP2D6",
            "name": "cytochrome P450 family 2 subfamily D member 6",
        }
    ],
    "locations": [
        {
            # PharmVar and dbSNP each place the variant at the same GRCh38
            # position, in separate rows; dbSNP records a second alternate
            # allele there.
            "assembly": "GRCh38",
            "begin": 42130692,
            "end": 42130692,
            "referenceAllele": "G",
            "variantAlleles": ["A"],
            "variantHgvs": ["NC_000022.11:g.42130692G>A"],
            "source": "Pharmacogene Variation Consortium",
            "sequence": _sequence("NC_000022.11", "[GRCh38]chr22"),
        },
        {
            "assembly": "GRCh38",
            "begin": 42130692,
            "end": 42130692,
            "referenceAllele": "G",
            "variantAlleles": ["A", "C"],
            "variantHgvs": [
                "NC_000022.11:g.42130692G>A",
                "NC_000022.11:g.42130692G>C",
            ],
            "source": "dbSnp",
            "sequence": _sequence("NC_000022.11", "[GRCh38]chr22"),
        },
        {
            "assembly": "GRCh37",
            "begin": 42526694,
            "end": 42526694,
            "referenceAllele": "G",
            "variantAlleles": ["A", "C"],
            "variantHgvs": [
                "NC_000022.10:g.42526694G>A",
                "NC_000022.10:g.42526694G>C",
            ],
            "source": "dbSnp",
            "sequence": _sequence("NC_000022.10", "[GRCh37]chr22"),
        },
        {
            # A RefSeqGene position: a real coordinate, on no genome build.
            "begin": 4300,
            "end": 4300,
            "referenceAllele": "C",
            "variantAlleles": ["G", "T"],
            "variantHgvs": ["NG_008376.3:g.4300C>G", "NG_008376.3:g.4300C>T"],
            "source": "dbSnp",
            "sequence": _sequence("NG_008376.3", "NG_008376.3"),
        },
    ],
    "altNames": {
        "synonym": [
            "NC_000022.10:g.42526694G=",
            "NC_000022.10:g.42526694G>A",
            "NC_000022.11:g.42130692G=",
            "NC_000022.11:g.42130692G>A",
            "NG_008376.3:g.4300C>T",
            "NM_000106.5:c.100C>T",
            "NP_000097.3:p.Pro34Ser",
        ]
    },
    "crossReferences": [{"resource": "dbSNP", "resourceId": "rs1065852"}],
}

# rs9923231, the warfarin dosing variant: PharmGKB relates one variant to three
# genes, so a singular `gene` could only have named one of them.
RS9923231 = {
    "objCls": "Variant",
    "id": "PA166155091",
    "symbol": "rs9923231",
    "name": "rs9923231",
    "relatedGenes": [
        {"objCls": "Gene", "id": "PA162391995", "symbol": "BCKDK"},
        {"objCls": "Gene", "id": "PA162392819", "symbol": "PRSS53"},
        {"objCls": "Gene", "id": "PA133787052", "symbol": "VKORC1"},
    ],
    "locations": [
        {
            "assembly": "GRCh38",
            "begin": 31096368,
            "end": 31096368,
            "referenceAllele": "C",
            "variantAlleles": ["A", "G", "T"],
            "variantHgvs": ["NC_000016.10:g.31096368C>T"],
            "source": "dbSnp",
            "sequence": _sequence("NC_000016.10", "[GRCh38]chr16"),
        },
        {
            "assembly": "GRCh37",
            "begin": 31107689,
            "end": 31107689,
            "referenceAllele": "C",
            "variantAlleles": ["A", "G", "T"],
            "variantHgvs": ["NC_000016.9:g.31107689C>T"],
            "source": "dbSnp",
            "sequence": _sequence("NC_000016.9", "[GRCh37]chr16"),
        },
    ],
    "altNames": {"synonym": []},
}

# One CYP2C19 record as the `min` listing returns it, trimmed.
MIN_ANNOTATION = {
    "id": 1451905420,
    "accessionId": "PA166280001",
    "levelOfEvidence": {"term": "3"},
    "location": {"genes": [{"id": "PA124", "symbol": "CYP2C19"}]},
    "name": "CYP2C19*1, CYP2C19*2, CYP2C19*3; ... (level 3 Efficacy)",
    "relatedChemicals": [],
    "relatedGuidelines": [],
    "relatedLabels": [],
    "types": ["Efficacy"],
}

# The ten keys /data/summaryAnnotation carries under `base` and not under
# `min`, measured on the CYP2C19 listing.
BASE_ONLY_FIELDS = {
    "allelePhenotypes",
    "conflictingVariantAnnotationIds",
    "history",
    "objCls",
    "overrideLevel",
    "pediatric",
    "relatedAlleles",
    "relatedDiseases",
    "score",
    "scoreDetails",
}


def _config(name):
    for entry in json.loads(CONFIG.read_text(encoding="utf-8")):
        if entry.get("name") == name:
            return entry
    raise AssertionError(f"{name} is not declared in {CONFIG.name}")


def _tool(operation, payload):
    tool = PharmGKBTool({"fields": {"operation": operation}})
    tool._request_json = Mock(return_value=(200, {"data": payload}, ""))
    return tool


def _variant(payload=RS1065852):
    tool = _tool("search_variants", [payload])
    result = tool.run({"query": payload["symbol"]})
    assert result["status"] == "success", result.get("error")
    return tool, result["data"][0]


def _by_assembly(record):
    return {row["assembly"]: row for row in record["genome_coordinates"]}


def test_the_variant_search_asks_for_the_projection_that_carries_gene_and_position():
    """`base` has no locations and no relatedGenes, so it cannot be the one."""
    tool, _ = _variant()
    url, params = tool._request_json.call_args[0]

    assert url.endswith("/data/variant"), url
    assert params["name"] == "rs1065852"
    # ClinPGx offers min/base/max and refuses a field list (HTTP 400), so this
    # is the only projection that answers the question the tool is for.
    assert params["view"] == "max", (
        "the variant search must ask for the projection that carries "
        f"`locations` and `relatedGenes`; it asked for {params['view']!r}"
    )


def test_a_variant_carries_its_position_on_every_build_with_the_build_named():
    """Both builds, each labelled, and the 1-based convention stated."""
    _, record = _variant()
    rows = _by_assembly(record)

    assert set(record["assemblies_reported"]) == {"GRCh37", "GRCh38"}
    assert rows["GRCh38"]["chromosome"] == "chr22"
    assert rows["GRCh38"]["begin"] == 42130692
    assert rows["GRCh38"]["reference_sequence"] == "NC_000022.11"
    assert rows["GRCh37"]["begin"] == 42526694
    assert rows["GRCh37"]["reference_sequence"] == "NC_000022.10"
    # The two positions differ by ~396 kb: naming the build is the whole point.
    assert rows["GRCh38"]["begin"] != rows["GRCh37"]["begin"]
    for row in record["genome_coordinates"]:
        assert "1-based" in row["coordinate_system"]


def test_every_alternate_allele_at_the_position_is_kept():
    """A different alternate allele is a different variant, so none is dropped.

    PharmGKB stores one `locations` row per source; merging them must take the
    union of their alleles, not whichever row arrived first. rs1065852's
    PharmVar row lists only A at chr22:42,130,692 while its dbSNP row lists A
    and C.
    """
    _, record = _variant()
    grch38 = _by_assembly(record)["GRCh38"]

    assert sorted(grch38["variant_alleles"]) == ["A", "C"]
    assert sorted(grch38["sources"]) == [
        "Pharmacogene Variation Consortium",
        "dbSnp",
    ]
    assert "NC_000022.11:g.42130692G>C" in grch38["variant_hgvs"]


def test_a_variant_carries_the_hgvs_names_that_identify_it():
    """An rsID, a coordinate tuple and an HGVS string must be checkable.

    The kind is read off the RefSeq accession prefix, not off PharmGKB's own
    altHgvs keys, whose "c" holds the genomic name and whose "g" holds the
    RefSeqGene name.
    """
    _, record = _variant()
    names = record["hgvs_names"]

    assert names["protein"] == ["NP_000097.3:p.Pro34Ser"]
    assert names["transcript"] == ["NM_000106.5:c.100C>T"]
    assert sorted(names["genomic"]) == [
        "NC_000022.10:g.42526694G>A",
        "NC_000022.11:g.42130692G>A",
    ]
    # "...G=" names the reference, not the variant that was asked about.
    assert not any(n.endswith("=") for group in names.values() for n in group)


def test_a_variant_related_to_several_genes_names_all_of_them():
    """rs9923231 is related to BCKDK, PRSS53 and VKORC1, not to one of them."""
    _, record = _variant(RS9923231)

    assert [gene["symbol"] for gene in record["genes"]] == [
        "BCKDK",
        "PRSS53",
        "VKORC1",
    ]
    assert record["genes"][2]["pharmgkb_id"] == "PA133787052"


def test_a_refseqgene_position_is_not_reported_as_a_genomic_one():
    """NG_/NT_/NW_ coordinates are real, but they are on no genome build."""
    _, record = _variant()

    assert all(row["assembly"] for row in record["genome_coordinates"])
    others = record["non_assembly_coordinates"]
    assert [row["reference_sequence"] for row in others] == ["NG_008376.3"]
    assert others[0]["assembly"] is None


def test_the_gene_search_still_asks_only_for_the_base_projection():
    """Gene `base` already carries both builds, so it must not be widened."""
    tool = _tool("search_genes", [{"symbol": "CYP2D6", "id": "PA128"}])
    tool.run({"query": "CYP2D6"})
    url, params = tool._request_json.call_args[0]

    assert url.endswith("/data/gene"), url
    assert params["symbol"] == "CYP2D6"
    assert params["view"] == "base", params["view"]


def test_the_declared_schema_matches_what_a_variant_payload_contains():
    """The schema promised `location` and `gene`; no payload has either."""
    declared = _config("PharmGKB_search_variants")["return_schema"]["items"][
        "properties"
    ]

    assert "location" not in declared
    assert "gene" not in declared
    # Everything the wrapper puts in the answer is declared, so the schema and
    # the payload say the same thing in both directions.
    _, record = _variant()
    for key in (
        "genes",
        "genome_coordinates",
        "assemblies_reported",
        "non_assembly_coordinates",
        "hgvs_names",
        "relatedGenes",
        "locations",
        "altNames",
        "crossReferences",
    ):
        assert key in record, f"{key} missing from the answer"
        assert key in declared, f"{key} is returned but not declared"


def test_the_omitted_field_list_names_every_field_the_listing_drops():
    """7 of 10 were named, and the conflicting-evidence handle was not one."""
    result = _tool("clinical_annotations", [MIN_ANNOTATION] * 77).run(
        {"gene": "CYP2C19", "limit": 2}
    )
    metadata = result["metadata"]

    assert set(metadata["omitted_fields"]) == BASE_ONLY_FIELDS
    # The one a clinical reader cannot afford to miss gets named outright: an
    # annotation with conflicting variant annotations behind it reads, without
    # it, as an unopposed verdict.
    assert "conflictingVariantAnnotationIds" in metadata["conflicting_annotations_note"]
