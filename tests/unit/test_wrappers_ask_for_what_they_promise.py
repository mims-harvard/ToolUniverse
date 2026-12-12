"""Wrappers that selected a fraction of a record and returned it as the record.

The row axis of "part of a result returned as all of it" was swept in #824:
~300 search/list tools now report `returned`, `total_results`, `has_more`,
`truncated` and `result_set_complete`. This file guards the other axis. A
wrapper can hand back a record whose fields it chose by hand, say
`status: success`, and give no sign that the upstream offered more -- and the
row-axis metadata makes it read as audited while it does so.

Measured against the live APIs on 2026-11-06, before the fix:

    civic_get_assertion            {description, id, status} of 45 Assertion
                                   fields. No assertionType, assertionDirection,
                                   ampLevel, acmgCodes, disease or evidenceItems
                                   -- the clinical substance of an assertion.
    civic_get_evidence_item        source was {"citation": "Vardiman et al.,
                                   2009"} of 32 Source fields: no citationId
                                   (the PMID), no journal, and no `retracted`,
                                   so an agent could not tell that evidence
                                   rested on a withdrawn paper.
    civic_get_variant              no coordinates, alleleRegistryId or
                                   maneSelectTranscript: the variant's position
                                   was absent from a variant record.
    OpenTargets_get_evidence_by_   accepts 23 datasourceIds and selected the
      datasource                   same 9 datasource-agnostic fields for all of
                                   them: eva gave 270 records with no
                                   clinicalSignificances, gwas_credible_sets
                                   rows with no credibleSet, impc none of the
                                   mouse-model fields.
    OpenNeuro_advanced_search      edges { node { id } } -- a faceted search
                                   returning bare accessions, less than the
                                   plain list tool beside it returns.
    ClinVar_get_submitted_records  7 fields per submission, while the efetch XML
                                   it already parses carries MethodType and
                                   Origin on all 45 submissions of
                                   VCV000013961, ContributesToAggregate-
                                   Classification 85 times, ClinicalFeatures 11,
                                   Age 8 and Sex 5.

WHY THIS IS A LIST AND NOT A RULE. Two static rules were tried first and both
are wrong in both directions, the way Lesson 13 warns. "Every field a
return_schema declares must appear in the query" flags 43 of 102 GraphQL tools,
nearly all legitimately: `details`/`expected`/`next_steps` belong to the error
envelope and the disease_target_score family synthesises `disease_info` and
`target_scores` in Python. The reverse, "every field the query selects must be
declared", flags 69 of 102, because a schema may describe a nested object as a
bare `{"type": "object"}` and a flat name comparison cannot see inside it. So
the shape is not derivable from the config, and these are the measured cases.
"""

import json
import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
DATA = REPO / "src" / "tooluniverse" / "data"


def _config(tool_name):
    for path in sorted(DATA.glob("*.json")):
        try:
            payload = json.loads(path.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, list):
            continue
        for cfg in payload:
            if isinstance(cfg, dict) and cfg.get("name") == tool_name:
                return cfg
    raise AssertionError(f"{tool_name} is not in the catalogue")


def _query(tool_name):
    cfg = _config(tool_name)
    fields = cfg.get("fields") or {}
    for candidate in (
        fields.get("query") if isinstance(fields, dict) else None,
        fields.get("query_schema") if isinstance(fields, dict) else None,
        cfg.get("query_schema"),
    ):
        if isinstance(candidate, str) and re.search(r"\b(query|mutation)\b", candidate):
            return candidate
    raise AssertionError(f"{tool_name} carries no GraphQL query")


# (tool, field, why it is the substance of what the tool answers)
SUBSTANCE = [
    ("civic_get_assertion", "assertionType", "what kind of claim the assertion makes"),
    ("civic_get_assertion", "assertionDirection", "whether it supports or refutes"),
    ("civic_get_assertion", "ampLevel", "the AMP/ASCO/CAP tier a clinician acts on"),
    ("civic_get_assertion", "acmgCodes", "the ACMG codes behind a germline call"),
    ("civic_get_assertion", "disease", "the disease the assertion is about"),
    ("civic_get_assertion", "therapies", "the therapies it concerns"),
    ("civic_get_assertion", "molecularProfile", "the profile it is made on"),
    ("civic_get_assertion", "evidenceItemsCount", "how much evidence it integrates"),
    (
        "civic_search_assertions",
        "ampLevel",
        "triage a result set without a call per row",
    ),
    (
        "civic_search_assertions",
        "assertionType",
        "triage a result set without a call per row",
    ),
    (
        "civic_get_evidence_item",
        "citationId",
        "the PMID, without which the citation cannot be resolved",
    ),
    (
        "civic_get_evidence_item",
        "retracted",
        "whether the evidence rests on a withdrawn paper",
    ),
    ("civic_get_evidence_item", "journal", "where it was published"),
    ("civic_get_evidence_item", "evidenceRating", "the curator's confidence"),
    ("civic_search_evidence_items", "citationId", "a resolvable citation per row"),
    (
        "civic_search_evidence_items",
        "retracted",
        "a retracted source must be visible in a list too",
    ),
    ("civic_get_variant", "coordinates", "where the variant is"),
    (
        "civic_get_variant",
        "alleleRegistryId",
        "the ClinGen allele id for cross-referencing",
    ),
    (
        "civic_get_variant",
        "maneSelectTranscript",
        "the transcript clinical reporting uses",
    ),
    (
        "OpenTargets_get_evidence_by_datasource",
        "clinicalSignificances",
        "the ClinVar payload",
    ),
    ("OpenTargets_get_evidence_by_datasource", "alleleOrigins", "the ClinVar payload"),
    ("OpenTargets_get_evidence_by_datasource", "credibleSet", "the GWAS statistics"),
    (
        "OpenTargets_get_evidence_by_datasource",
        "diseaseModelAssociatedHumanPhenotypes",
        "the IMPC payload",
    ),
    (
        "OpenTargets_get_evidence_by_datasource",
        "statisticalMethod",
        "the gene-burden payload",
    ),
    (
        "OpenTargets_get_evidence_by_datasource",
        "log2FoldChangeValue",
        "the expression-atlas payload",
    ),
    ("OpenTargets_get_evidence_by_datasource", "mutatedSamples", "the IntOGen payload"),
    ("OpenNeuro_advanced_search", "name", "a search result a human can read"),
    (
        "OpenNeuro_advanced_search",
        "latestSnapshot",
        "modalities, subjects and the BIDS description",
    ),
]


@pytest.mark.parametrize(
    "tool, field, why", SUBSTANCE, ids=[f"{t}:{f}" for t, f, _ in SUBSTANCE]
)
def test_the_query_asks_for_the_field_the_tool_is_about(tool, field, why):
    query = _query(tool)

    assert re.search(rf"\b{re.escape(field)}\b", query), (
        f"{tool} does not ask its API for {field!r} -- {why}. The tool would "
        "answer status: success without it and say nothing about the omission."
    )


CLINVAR_SUBMISSION_FIELDS = [
    (
        "contributes_to_aggregate_classification",
        "which submitters ClinVar counted; 23 of 45 on VCV000013961",
    ),
    ("collection_methods", "clinical testing versus literature curation"),
    ("origins", "germline versus somatic, as the submitter reported it"),
    ("affected_status", "whether the observed individuals were affected"),
    ("sex", "reported on 5 of 45 submissions"),
    ("ages", "reported on 4 of 45 submissions"),
    ("clinical_features", "the observed phenotypes, as HPO ids"),
    ("assertion_method", "the guideline the submitter classified under"),
    ("citations", "the PubMed ids the submission cites"),
]


@pytest.mark.parametrize(
    "field, why",
    CLINVAR_SUBMISSION_FIELDS,
    ids=[f for f, _ in CLINVAR_SUBMISSION_FIELDS],
)
def test_clinvar_submissions_declare_the_per_submitter_facts(field, why):
    """The aggregate record cannot carry these; only the SCV can."""
    cfg = _config("ClinVar_get_submitted_records")
    schema = cfg["return_schema"]["oneOf"][0]
    props = schema["properties"]["submissions"]["items"]["properties"]

    assert field in props, f"submissions[] does not declare {field!r} -- {why}"


def test_the_clinvar_parser_reads_those_fields_from_the_xml():
    """The schema would be a promise the parser does not keep otherwise."""
    source = (REPO / "src" / "tooluniverse" / "clinvar_submitted_tool.py").read_text()

    for path in (
        "ContributesToAggregateClassification",
        "Method/MethodType",
        "Sample",
        'TraitSet[@Type="Finding"]/Trait',
        "AttributeSet/Attribute",
    ):
        assert path in source, f"the parser no longer reads {path!r}"


def test_the_bigg_gene_endpoint_is_reachable_through_a_tool():
    """BiGGModelsTool implemented get_gene; no config exposed it.

    The paper that prompted this found "no wrapper for
    /api/v2/models/{model_id}/genes/{gene_id}" -- and the handler was there all
    along, registered in the operation table with nothing able to call it.
    """
    gene = _config("BiGG_get_gene")
    listing = _config("BiGG_list_model_genes")

    assert gene["fields"]["operation"] == "get_gene"
    assert listing["fields"]["operation"] == "get_model_genes"
    assert set(gene["parameter"]["required"]) == {"model_id", "gene_id"}
    declared = gene["return_schema"]["properties"]["gene"]["properties"]
    for field in ("protein_sequence", "dna_sequence", "strand", "leftpos", "rightpos"):
        assert field in declared, f"BiGG_get_gene does not declare {field!r}"


def test_no_tool_is_typed_against_the_retired_opentargets_genetics_host():
    """`api.genetics.opentargets.org` no longer resolves.

    `OpenTargetGenetics` was registered against it and used by 0 of 2820
    configs, so its only possible outcome was a DNS failure for whoever wrote
    the next config against it. The GWAS and variant tools that look like its
    successors are type OpenTarget and run against the platform endpoint.
    """
    # Code only. graphql_tool.py carries a comment naming the host and saying
    # why the type is gone, which is the thing that stops someone adding it
    # back; banning the name outright would delete that explanation.
    package = REPO / "src" / "tooluniverse"
    offenders = []
    for path in sorted(package.rglob("*.py")):
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if "api.genetics.opentargets.org" not in line:
                continue
            if line.lstrip().startswith("#"):
                continue
            offenders.append(f"{path.relative_to(REPO)}:{number}")
    assert offenders == [], (
        "the retired Open Targets Genetics host is used (not merely explained) "
        "in: " + ", ".join(offenders)
    )

    used = []
    for path in sorted(DATA.glob("*.json")):
        try:
            payload = json.loads(path.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(payload, list):
            used += [
                c.get("name")
                for c in payload
                if isinstance(c, dict) and c.get("type") == "OpenTargetGenetics"
            ]
    assert used == [], f"tools still typed OpenTargetGenetics: {used}"


# ── A documented empty result its own schema forbids ────────────────────────
#
# Nine tool classes answer `{"status": "success", "data": None}` with a message
# saying the record does not exist. That is deliberate and the repo has reasoned
# about it: test_alphamissense_failure_visibility.py calls a 404 for a position
# outside the API's coverage "a legitimate empty result, not a failure", as
# against a rate limit or a 5xx. 300 other returns in the package report
# not-found as `status: "error"`, so these 17 sites are the minority -- but they
# are the considered minority, and this file does not reverse that.
#
# What was wrong is that 13 of the 15 tools reachable on those paths declared a
# `return_schema` that REJECTS the value they return. `jsonschema.validate`
# refused it: "None is not of type 'object'". A tool answering outside its own
# contract is the same defect as a wrapper dropping a field, one level up.
#
# ExpressionAtlas_get_experiment has since LEFT this list, in the other
# direction: measured against GxA_get_experiment_info over the same resource,
# the two disagreed about E-MTAB-5214 and the one reporting success was the
# wrong one, so its 404 is an error now. Fourteen remain. Being on this list
# is a claim that a successful empty result is the right answer for that
# tool's miss; it is not a licence, and the claim is re-checkable per tool.
#
# NOT DERIVABLE AT CLASS LEVEL, which is why this is a list. An AST scan finds
# the nine classes mechanically, but a class serves several tools and only some
# of its operations can reach the empty-success return: the rule "every tool
# typed to such a class must admit null" flags 16 more -- DepMap_search_genes,
# Pharos_search_targets, ExpressionAtlas_search_experiments and the like, whose
# empty answer is an empty list, not a null. Declaring those nullable would be
# a new untruth. The mapping from method to operation is per-class, so the
# tools below were resolved by reading each dispatcher.

EMPTY_RESULT_TOOLS = [
    ("AlphaMissense_get_residue_scores", "no AlphaMissense data for the position"),
    ("AlphaMissense_get_variant_score", "no AlphaMissense data for the position"),
    ("CADD_get_position_scores", "no CADD score for the position"),
    ("CADD_get_range_scores", "no CADD scores in the range"),
    ("CADD_get_variant_score", "no CADD score for the variant"),
    ("ComplexPortal_get_complex", "complex not found"),
    ("DepMap_get_cell_line", "cell line not found"),
    ("EVE_get_gene_info", "gene not found in Ensembl"),
    ("IMPC_get_gene_summary", "gene not yet phenotyped by IMPC"),
    ("IUCN_get_conservation_status", "no IUCN assessment for the name"),
    ("Pharos_get_ligand_targets", "no ligand found"),
    ("Pharos_get_target", "no target found"),
    ("Pharos_get_target_expression", "no target found"),
    ("Pharos_get_target_ligands", "no target found"),
]


@pytest.mark.parametrize(
    "tool, case", EMPTY_RESULT_TOOLS, ids=[t for t, _ in EMPTY_RESULT_TOOLS]
)
def test_the_schema_admits_the_empty_result_the_tool_returns(tool, case):
    jsonschema = pytest.importorskip("jsonschema")
    schema = _config(tool)["return_schema"]

    # An envelope-kind schema describes the whole return; an inner-data one
    # describes `data`, and is validated against `result["data"]`.
    is_envelope = "status" in (schema.get("properties") or {})
    probe = {"status": "success", "data": None} if is_envelope else None

    try:
        jsonschema.validate(probe, schema)
    except jsonschema.ValidationError as exc:
        pytest.fail(
            f"{tool} answers a successful empty result for {case}, and its own "
            f"return_schema rejects it: {str(exc).splitlines()[0]}"
        )


def test_an_exclusivity_guard_does_not_reject_the_null_it_allows():
    """`not: {required: ["error"]}` is vacuously true for a non-object.

    598 success branches carry that guard. Widening four of them to admit null
    made the guard reject the very null the branch had just allowed, because
    JSON Schema applies `required` only to objects and a null satisfies it by
    default. Scoping the guard with `"type": "object"` is the fix, and this
    checks no nullable branch is left in the broken state.
    """
    jsonschema = pytest.importorskip("jsonschema")
    offenders = []
    for path in sorted(DATA.glob("*.json")):
        try:
            payload = json.loads(path.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, list):
            continue
        for cfg in payload:
            schema = cfg.get("return_schema") if isinstance(cfg, dict) else None
            if not isinstance(schema, dict):
                continue
            for branch in schema.get("oneOf") or []:
                if not isinstance(branch, dict):
                    continue
                guard = branch.get("not")
                if not (isinstance(guard, dict) and guard.get("required") == ["error"]):
                    continue
                declared = branch.get("type")
                nullable = declared == "null" or (
                    isinstance(declared, list) and "null" in declared
                )
                if not nullable:
                    continue
                try:
                    jsonschema.validate(None, schema)
                except jsonschema.ValidationError:
                    offenders.append(cfg.get("name"))
    assert offenders == [], (
        "these schemas allow null in the success branch and then reject it in "
        f"the exclusivity guard: {sorted(set(offenders))}"
    )


# ---------------------------------------------------------------------------
# gnomAD variant tools: an allele frequency without its QC context.
#
# Measured live against gnomad.broadinstitute.org/api on 2026-12-12, before the
# fix. `gnomad_get_variant` selected `genome { af an ac }` / `exome { af an ac }`
# of the 16 fields each callset carries, and `gnomad_get_variant_populations`
# the same three plus per-ancestry `id ac an`. Both returned `status: success`
# and said nothing about the rest. The dropped fields are not bulk -- they are
# the context that tells a reader whether the frequency may be trusted:
#
#   filters            1-55051665-G-T (gnomad_r4) exome is af 0.00016, ac 10,
#                      filters ["AS_VQSR"] -- a variant that FAILED QC. The tool
#                      surfaced the af and nothing said the variant did not pass.
#                      901 of 1833 variants in 1:55051215-55053000 carry a
#                      non-empty filter.
#   homozygote_count   rs7412 (19-44908822-C-T, gnomad_r3) has 546 genome
#                      homozygotes; presence of homozygotes is primary evidence
#                      against a severe recessive role, and ac/an cannot show it.
#   faf95              rs7412 faf95.popmax 0.102 -- the ACMG-recommended
#                      filtering allele frequency the BA1/BS1 benign rules apply
#                      to, dropped from a tool built for clinical variant lookup.
#   hemizygote_count   the chrX/Y companion of homozygote_count.
#   flags              variant-level gnomAD flags (par/lcr/segdup/lc_lof).
#
# populations is correctly scoped to per-ancestry rows (the aggregate tool is
# the sibling), so faf95 stays out of it; but the QC filter and the per-ancestry
# homozygote counts belong beside every ancestry frequency it reports.
GNOMAD_VARIANT_FIELDS = [
    (
        "gnomad_get_variant",
        "filters",
        "whether the reported af came from a variant that passed QC",
    ),
    (
        "gnomad_get_variant",
        "homozygote_count",
        "homozygotes argue against a severe recessive role; ac/an cannot show it",
    ),
    (
        "gnomad_get_variant",
        "hemizygote_count",
        "the chrX/Y companion of the homozygote count",
    ),
    (
        "gnomad_get_variant",
        "faf95",
        "the ACMG filtering allele frequency the BA1/BS1 rules apply to",
    ),
    (
        "gnomad_get_variant",
        "flags",
        "variant-level gnomAD flags (par/lcr/segdup) that qualify the frequencies",
    ),
    (
        "gnomad_get_variant_populations",
        "filters",
        "the QC status of the callset every per-ancestry frequency comes from",
    ),
    (
        "gnomad_get_variant_populations",
        "homozygote_count",
        "a recessive interpretation turns on whether an ancestry has homozygotes",
    ),
    (
        "gnomad_get_variant_populations",
        "hemizygote_count",
        "the chrX/Y companion of the homozygote count",
    ),
]


@pytest.mark.parametrize(
    "tool, field, why",
    GNOMAD_VARIANT_FIELDS,
    ids=[f"{t}:{f}" for t, f, _ in GNOMAD_VARIANT_FIELDS],
)
def test_the_gnomad_variant_query_asks_for_the_qc_context(tool, field, why):
    """The variant tools returned a bare af; its QC context must be asked for."""
    query = _query(tool)
    assert re.search(rf"\b{re.escape(field)}\b", query), (
        f"{tool} does not ask gnomAD for {field!r} -- {why}. It would report "
        "status: success with a bare af and say nothing about the omission."
    )


def test_gnomad_variant_schema_declares_the_qc_context():
    """A field in the query that the schema does not declare is still invisible
    to the agent that reads the contract."""
    cfg = _config("gnomad_get_variant")
    variant = cfg["return_schema"]["oneOf"][0]["properties"]["variant"]["properties"]
    assert "flags" in variant, "variant-level flags not declared"
    for callset in ("genome", "exome"):
        props = variant[callset]["properties"]
        for field in ("homozygote_count", "hemizygote_count", "filters", "flags", "faf95"):
            assert field in props, f"{callset} does not declare {field!r}"


def test_gnomad_populations_handler_surfaces_the_qc_context():
    """gnomADGetVariantPopulations rebuilds its output dict field by field, so
    asking the API is not enough -- the handler has to emit what it fetched."""
    source = (REPO / "src" / "tooluniverse" / "gnomad_tool.py").read_text()
    # callset level
    for anchor in (
        'callset.get("filters")',
        'callset.get("flags")',
        'callset.get("homozygote_count")',
        'callset.get("hemizygote_count")',
    ):
        assert anchor in source, f"populations callset no longer emits {anchor}"
    # per-ancestry level
    for anchor in ('pop.get("homozygote_count")', 'pop.get("hemizygote_count")'):
        assert anchor in source, f"populations ancestry row no longer emits {anchor}"
    # variant-level flags
    assert 'variant.get("flags")' in source, "populations drops variant-level flags"


# ── Open Targets variant genetics detail tools ──────────────────────────────
#
# Two record tools in opentarget_genetics_tools.json returned a fraction of the
# type they are named after, while a sibling over the same API asked for most
# of it. Measured live on 2026-12-12 (variant 19_44908822_C_T / rs7412, APOE,
# and 1_97450058_C_T / rs3918290, DPYD):
#
#   OpenTargets_get_variant_pharmacogenomics  asked 7 of 22 Pharmacogenomics
#       fields; OpenTargets_drug_pharmacogenomics_data over the same type asks
#       20. The PGx rows carried genotype ("CT"), target ({APOE}), literature
#       (["12042669"]) and studyId on every one of the 20 rows, and the tool
#       returned none of them -- so a variant PGx annotation came back without
#       the genotype it applies to, the gene it is about, or a citation.
#
#   OpenTargets_get_variant_transcript_consequences  asked 7 of 15
#       TranscriptConsequence fields. On rs7412 the dropped codons
#       ("Cgc/Tgc"), uniprotAccessions (["P02649"]) and distanceFromTss
#       (-3026) were populated, and on rs3918290 lofteePrediction was "HC" --
#       the functional-impact detail the tool's own description promises
#       ("distance transcript", SIFT/PolyPhen/LOFTEE).

OPENTARGETS_VARIANT_SUBSTANCE = [
    (
        "OpenTargets_get_variant_pharmacogenomics",
        "genotype",
        "the genotype the annotation applies to; genotypeAnnotationText is prose about it",
    ),
    (
        "OpenTargets_get_variant_pharmacogenomics",
        "target",
        "the gene the PGx annotation is about (SLCO1B1, CYP2C19, DPYD)",
    ),
    (
        "OpenTargets_get_variant_pharmacogenomics",
        "literature",
        "the PubMed ids that are the annotation's provenance",
    ),
    (
        "OpenTargets_get_variant_pharmacogenomics",
        "studyId",
        "the source clinical-annotation accession",
    ),
    (
        "OpenTargets_get_variant_pharmacogenomics",
        "variantFunctionalConsequence",
        "the Sequence Ontology consequence of the variant",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "lofteePrediction",
        "LOFTEE loss-of-function confidence (HC/LC)",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "siftPrediction",
        "SIFT pathogenicity score for a missense consequence",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "polyphenPrediction",
        "PolyPhen pathogenicity score for a missense consequence",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "codons",
        "the reference/alternate codon of a coding consequence",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "uniprotAccessions",
        "the protein the transcript encodes",
    ),
    (
        "OpenTargets_get_variant_transcript_consequences",
        "distanceFromTss",
        "the 'distance transcript' the description names",
    ),
]


@pytest.mark.parametrize(
    "tool, field, why",
    OPENTARGETS_VARIANT_SUBSTANCE,
    ids=[f"{t.split('_',2)[-1]}:{f}" for t, f, _ in OPENTARGETS_VARIANT_SUBSTANCE],
)
def test_opentargets_variant_query_asks_for_the_substance(tool, field, why):
    """The record tool must ask its API for the field that is its substance."""
    query = _query(tool)
    assert re.search(rf"\b{re.escape(field)}\b", query), (
        f"{tool} does not ask its API for {field!r} -- {why}. The tool would "
        "answer status: success without it and say nothing about the omission."
    )


@pytest.mark.parametrize(
    "tool, field, why",
    OPENTARGETS_VARIANT_SUBSTANCE,
    ids=[f"{t.split('_',2)[-1]}:{f}" for t, f, _ in OPENTARGETS_VARIANT_SUBSTANCE],
)
def test_opentargets_variant_schema_declares_the_substance(tool, field, why):
    """A query that asks for a field whose schema never declares it only
    half-exists; the schema is the contract the agent reads."""
    cfg = _config(tool)
    variant = cfg["return_schema"]["oneOf"][0]["properties"]["variant"]["properties"]
    row_type = "pharmacogenomics" if "pharmaco" in tool else "transcriptConsequences"
    props = variant[row_type]["items"]["properties"]
    assert field in props, f"{tool} return_schema does not declare {field!r} -- {why}"
