"""
gnomAD GraphQL API Tool

This tool provides access to the gnomAD (Genome Aggregation Database) for
population genetics data, variant frequencies, and gene constraint metrics
using GraphQL.
"""

import re
import requests
from typing import Dict, Any, Optional, Tuple
from .base_tool import BaseTool
from .tool_registry import register_tool


# --- Dataset provenance ------------------------------------------------------
#
# Every gnomAD response echoes the dataset that actually answered and the
# assembly its coordinates are in, because neither was previously recoverable
# from the payload. Two facts make that dangerous rather than merely untidy:
#
# 1. The defaults in this family used to differ: `gnomad_get_variant`,
#    `gnomad_search_variants` and `gnomad_get_region` defaulted to `gnomad_r3`
#    while `gnomad_get_variant_populations` and `gnomad_get_constraint`
#    defaulted to `gnomad_r4`, so sibling calls on the same variant disagreed by
#    design. They all default to `gnomad_r4` now -- r3 is genomes-only, so an
#    exome-only variant such as BRAF V600E (7-140753336-A-T, ac=2/an=1460618 in
#    the v4 exomes, absent from r3) was reported as "Variant not found"
#    under the old default. The dataset is still echoed in every answer, because
#    a caller may select any of them.
# 2. gnomAD v3 is a genomes-only callset -- it has no exome component at all --
#    so under the r3 default `exome` is structurally null for *every* variant,
#    which is indistinguishable from "not observed in exomes". On GJB2 c.35delG
#    (13-20189546-AC-A) that silently hid the 10,423 exome allele observations
#    out of 1,461,600 alleles that `gnomad_r4` reports. ExAC is the mirror
#    image: exomes only, `genome` always null.
#
# Verified live against the API's own `variant.reference_genome` field and the
# per-dataset allele numbers for 13-20189546-AC-A (GRCh38) and
# 13-20763685-AC-A (GRCh37):
#   gnomad_r4, gnomad_r4_non_ukb       GRCh38  genome an=151882, exome an=1461600
#   gnomad_r3 + its five subsets       GRCh38  genome an=151764, exome null
#   gnomad_r2_1 + its four subsets     GRCh37  genome an=31334,  exome an=249362
#   exac                               GRCh37  genome null,      exome an=121352
# Structural-variant callsets follow the same version-to-assembly rule and have
# no exome/genome split at all, hence `None` rather than an empty tuple.
#
# Matched by prefix so subsets released later resolve without a code change.
_DATASET_FAMILIES = (
    # (dataset id prefix, reference assembly, callsets the dataset contains).
    # `None` means the callset has no exome/genome split at all (SV callsets).
    ("gnomad_sv_r2_1", "GRCh37", None),
    ("gnomad_sv_r4", "GRCh38", None),
    ("gnomad_r2_1", "GRCh37", ("genome", "exome")),
    ("gnomad_r3", "GRCh38", ("genome",)),
    ("gnomad_r4", "GRCh38", ("genome", "exome")),
    ("exac", "GRCh37", ("exome",)),
)

_DEFAULT_ASSEMBLY = "GRCh38"

# --- Mitochondrial variants --------------------------------------------------
#
# gnomAD serves mtDNA from a separate GraphQL query, `mitochondrial_variant`,
# because an mtDNA call has no genome/exome split and no diploid genotype: it is
# counted as homoplasmic (`ac_hom`) or heteroplasmic (`ac_het`). The `variant`
# query this family uses answers "Variant not found" for every mtDNA id, so
# m.3243A>G (MELAS, rs199474657) and m.8993T>G (NARP/Leigh) -- the two most
# requested mitochondrial variants in clinical genetics -- were reported absent
# from gnomAD while gnomAD in fact holds them: M-3243-A-G has an=56,383 with
# ac_het=6 and max_heteroplasmy 0.464 in gnomad_r4.
#
# Only v3 and v4 carry the mtDNA callset; v2 refuses it outright ("Mitochondrial
# variants are not available for gnomAD v2") and ExAC has none; so do the
# subsets of v3 and v4 ("Mitochondrial variants are not available for gnomAD v4
# (non-UK Biobank)"), so only the two full callsets qualify.
_MITOCHONDRIAL_CHROMOSOMES = ("M", "MT", "CHRM", "CHRMT")

# The reference sequences that name the mitochondrial genome in an HGVS id
# ("chr" is stripped before the comparison). NC_012920.1 is the rCRS.
_MITOCHONDRIAL_REFERENCES = ("M", "MT", "NC_012920.1", "NC_012920")

# m.3243A>G, chrM:m.3243A>G, NC_012920.1:m.3243A>G, chrM:g.3243A>G.
# Substitutions only: a deletion or duplication has no gnomAD id of this shape.
_MITOCHONDRIAL_HGVS = re.compile(
    r"^(?P<reference>[A-Za-z0-9_.]+:)?"
    r"(?P<kind>[mMgG])\.(?P<pos>\d+)"
    r"(?P<ref>[ACGTacgt]+)>(?P<alt>[ACGTacgt]+)$"
)

_MITOCHONDRIAL_DATASETS = ("gnomad_r4", "gnomad_r3")

_MITOCHONDRIAL_QUERY = (
    "query($variantId: String!, $dataset: DatasetId!) { "
    "mitochondrial_variant(variant_id: $variantId, dataset: $dataset) { "
    "variant_id reference_genome pos ref alt rsid rsids an ac_hom ac_het "
    "ac_hom_mnv excluded_ac max_heteroplasmy filters flags haplogroup_defining "
    "mitotip_score mitotip_trna_prediction pon_mt_trna_prediction "
    "pon_ml_probability_of_pathogenicity "
    "populations { id an ac_hom ac_het } } }"
)

_MITOCHONDRIAL_NOTE = (
    "Mitochondrial variant, answered by gnomAD's separate mtDNA callset "
    "(`mitochondrial_variant`). mtDNA has no exome/genome split and no diploid "
    "genotype, so there are no `genome`/`exome` blocks and no allele frequency "
    "in the usual sense: `ac_hom` counts homoplasmic carriers and `ac_het` "
    "heteroplasmic ones, out of `an` individuals, and `max_heteroplasmy` is the "
    "highest heteroplasmy level observed. `excluded_ac` counts carriers dropped "
    "by quality filters."
)


def mitochondrial_variant_id(variant_id: Any) -> Optional[str]:
    """Return the gnomAD mtDNA id (``M-3243-A-G``) for an mtDNA variant id.

    Accepts the spellings people really type, because gnomAD resolves only the
    ``M-pos-REF-ALT`` form with upper-case alleles:

    * the chromosome as ``M``, ``MT``, ``chrM``, ``chrMT`` (any case), with
      either ``-`` or ``:`` between the fields;
    * HGVS substitutions, which is how a mitochondrial variant is normally
      written in a clinic or a paper: ``m.3243A>G``, ``chrM:m.3243A>G``,
      ``NC_012920.1:m.3243A>G`` and ``chrM:g.3243A>G``.

    Returns None for anything else, a nuclear ``g.`` id included.
    """
    text = str(variant_id or "").strip()
    if not text:
        return None

    hgvs = _MITOCHONDRIAL_HGVS.match(text)
    if hgvs:
        reference, kind = hgvs.group("reference"), hgvs.group("kind").lower()
        # A bare "g." names a nuclear reference sequence; only "m." stands on
        # its own. "g." needs a mitochondrial reference in front of it.
        if kind == "g" and not reference:
            return None
        if (
            reference
            and reference.rstrip(":").upper().replace("CHR", "")
            not in _MITOCHONDRIAL_REFERENCES
        ):
            return None
        return (
            f"M-{int(hgvs.group('pos'))}-"
            f"{hgvs.group('ref').upper()}-{hgvs.group('alt').upper()}"
        )

    parts = text.replace(":", "-").split("-")
    if len(parts) == 4 and parts[0].upper() in _MITOCHONDRIAL_CHROMOSOMES:
        position, ref, alt = parts[1], parts[2].upper(), parts[3].upper()
        return f"M-{position}-{ref}-{alt}"
    return None


# --- Population rows -------------------------------------------------------
#
# gnomAD returns `populations` as ONE FLAT LIST that mixes four different kinds
# of row, with nothing but the shape of the `id` string telling them apart. On
# GJB2 c.35delG (13-20189546-AC-A, gnomad_r4) the genome callset returns 276 of
# them, in this order:
#
#   ancestry group            afr, amr, ami, asj, eas, fin, mid, nfe, sas,
#                             remaining
#   ...by sex                 afr_XX, afr_XY, ...
#   sex across all ancestries XX, XY
#   reference panel           hgdp:tu, hgdp:yoruba, 1kg:yri, 1kg:gbr, ... and
#                             each of those by sex
#
# A caller taking "the highest population frequency" over that list gets
# `hgdp:tu_XY` at af 0.0714 -- an HGDP reference panel of a few dozen people,
# stratified by sex, eleven times the overall genome frequency of 0.00627, and
# not a gnomAD ancestry group at all. That is how a subpopulation maximum comes
# to be reported as a population frequency, and the tool's own description
# promised only the ten ancestry groups "plus _XX/_XY sex splits", i.e. 30 rows.
#
# gnomAD v2 adds a fifth kind: SUBCONTINENTAL subdivisions of an ancestry group
# spelled with the same underscore as the sex strata (confirmed live on
# 13-20763685-AC-A, gnomad_r2_1: nfe_est, nfe_nwe, nfe_onf, nfe_seu, nfe_bgr,
# nfe_swe, eas_jpn, eas_kor, eas_oea). Only `_XX`/`_XY` are sexes, so the suffix
# is matched exactly rather than treated as "anything after an underscore".
_SEX_SUFFIXES = ("XX", "XY")

# gnomAD's ancestry-group codes, expanded. A bare code names no population to
# anybody reading the answer: "ami" is the Amish and "remaining" is gnomAD's
# bucket for individuals it could not assign to any group -- which is emphatically
# not a population, though it sits in the list looking like one.
_ANCESTRY_NAMES = {
    "afr": "African/African American",
    "ami": "Amish",
    "amr": "Admixed American",
    "asj": "Ashkenazi Jewish",
    "eas": "East Asian",
    "fin": "Finnish (European)",
    "mid": "Middle Eastern",
    "nfe": "Non-Finnish European",
    "sas": "South Asian",
    "oth": "Other (v2/v3 spelling of the unassigned bucket)",
    "remaining": "Remaining individuals, not assigned to any ancestry group",
    # v2 subcontinental subdivisions.
    "eas_jpn": "Japanese (subdivision of East Asian)",
    "eas_kor": "Korean (subdivision of East Asian)",
    "eas_oea": "Other East Asian (subdivision of East Asian)",
    "nfe_bgr": "Bulgarian (subdivision of Non-Finnish European)",
    "nfe_est": "Estonian (subdivision of Non-Finnish European)",
    "nfe_nwe": "North-western European (subdivision of Non-Finnish European)",
    "nfe_onf": "Other Non-Finnish European (subdivision of Non-Finnish European)",
    "nfe_seu": "Southern European (subdivision of Non-Finnish European)",
    "nfe_swe": "Swedish (subdivision of Non-Finnish European)",
}

# The v2 subcontinental codes above are subdivisions of an ancestry group that
# is ALSO in the list, so they get a grouping of their own: a maximum taken over
# grouping == "ancestry_group" must not mix a parent group with a slice of
# itself. Confirmed live on 13-20763685-AC-A (gnomad_r2_1 exomes): the list holds
# nfe and nfe_nwe, nfe_seu, nfe_est, nfe_onf, nfe_bgr, nfe_swe side by side.
_ANCESTRY_SUBGROUPS = frozenset(
    code for code in _ANCESTRY_NAMES if "_" in code and code != "remaining"
)

# The cohorts gnomAD reports beside its own ancestry groups. These are reference
# panels of tens to a few hundred people, included for comparison; their
# frequencies are not gnomAD ancestry-group frequencies and their denominators
# are orders of magnitude smaller.
_PANEL_COHORTS = {
    "hgdp": "Human Genome Diversity Project reference panel",
    "1kg": "1000 Genomes Project reference panel",
}


def describe_population_id(population_id: Any) -> Dict[str, Any]:
    """Say WHAT a gnomAD population row is, from its id alone.

    Returns the keys that let a caller filter the flat list down to one level
    before comparing or maximising over it: `grouping` (which of the kinds
    above), `ancestry_id`/`ancestry` (the group, with the sex suffix and the
    cohort prefix removed), `cohort` and `sex`.
    """
    text = str(population_id or "")
    cohort = None
    body = text
    if ":" in text:
        prefix, _, body = text.partition(":")
        cohort = prefix.lower()

    sex = None
    for suffix in _SEX_SUFFIXES:
        if body == suffix:
            sex, body = suffix, ""
            break
        if body.endswith("_" + suffix):
            sex, body = suffix, body[: -len(suffix) - 1]
            break

    is_panel = cohort in _PANEL_COHORTS
    if not body:
        # No ancestry left: either a sex total across the whole callset, or
        # gnomAD's own unlabelled row (see _POPULATION_LIST_NOTE).
        grouping = "sex_total" if sex else "unlabelled"
    elif is_panel:
        grouping = "reference_panel_by_sex" if sex else "reference_panel"
    elif body in _ANCESTRY_SUBGROUPS:
        grouping = "ancestry_subgroup_by_sex" if sex else "ancestry_subgroup"
    else:
        grouping = "ancestry_group_by_sex" if sex else "ancestry_group"

    described: Dict[str, Any] = {
        "grouping": grouping,
        "ancestry_id": body or None,
        "sex": sex,
        "cohort": cohort or ("gnomad" if body or sex else None),
    }
    if is_panel:
        described["ancestry"] = f"{body} -- {_PANEL_COHORTS[cohort]}" if body else None
    else:
        described["ancestry"] = _ANCESTRY_NAMES.get(body)
    return described


_POPULATION_LIST_NOTE = (
    "`populations` is gnomAD's own flat list and mixes levels: gnomAD ancestry "
    "groups (grouping='ancestry_group'), the same groups split by sex "
    "('ancestry_group_by_sex'), in v2 their subcontinental subdivisions "
    "('ancestry_subgroup', e.g. nfe_nwe inside nfe), sex totals across every "
    "ancestry ('sex_total'), "
    "and -- in v3/v4 genomes -- HGDP and 1000 Genomes reference panels and their "
    "sex splits ('reference_panel', 'reference_panel_by_sex'), which are panels "
    "of tens to a few hundred people and are NOT gnomAD ancestry groups. A "
    "maximum taken over the whole list is therefore not a population frequency: "
    "on GJB2 c.35delG it lands on hgdp:tu_XY at af 0.071, eleven times the "
    "overall genome af. Filter on `grouping` == 'ancestry_group' before "
    "comparing, and read gnomAD's own grpmax/faf95 from gnomad_get_variant for "
    "the ACMG filtering allele frequency. Rows with grouping='unlabelled' carry "
    "no population id at all: gnomAD sends one in the v4 joint callset whose "
    "ac/an are the whole callset's totals, not a population's."
)


def summarise_population_levels(populations: list) -> Dict[str, Any]:
    """How many rows of each kind the list holds, plus the note explaining why
    that matters. Reported beside the rows so the mixture is visible without
    reading all 276 of them."""
    counts: Dict[str, int] = {}
    for row in populations:
        key = row.get("grouping") or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return {
        "population_row_counts": counts,
        "populations_note": _POPULATION_LIST_NOTE,
    }


def _ratio(count: Any, total: Any) -> Optional[float]:
    """count/total, or None when either is missing or total is zero."""
    if not isinstance(count, (int, float)) or not total:
        return None
    return count / total


def _mitochondrial_dataset_error(dataset: str) -> Dict[str, Any]:
    return {
        "status": "error",
        "error": (
            f"Dataset '{dataset}' has no mitochondrial callset: gnomAD serves "
            "mtDNA variants only from "
            f"{' and '.join(_MITOCHONDRIAL_DATASETS)}. Re-run with "
            "dataset='gnomad_r4'."
        ),
        "data": None,
    }


def build_mitochondrial_record(variant: Dict[str, Any]) -> Dict[str, Any]:
    """Shape one `mitochondrial_variant` payload into this family's answer."""
    an = variant.get("an")
    populations = [
        {
            "id": population.get("id"),
            # Same labelling as the nuclear callsets, so one reading habit works
            # across the family: the mtDNA list carries the ancestry groups and
            # their sex strata in one flat list too.
            **describe_population_id(population.get("id")),
            "an": population.get("an"),
            "ac_hom": population.get("ac_hom"),
            "ac_het": population.get("ac_het"),
            "af_hom": _ratio(population.get("ac_hom"), population.get("an")),
            "af_het": _ratio(population.get("ac_het"), population.get("an")),
        }
        for population in variant.get("populations") or []
    ]
    return {
        "variant_id": variant.get("variant_id"),
        "chrom": "M",
        "pos": variant.get("pos"),
        "ref": variant.get("ref"),
        "alt": variant.get("alt"),
        "rsid": variant.get("rsid"),
        "rsids": variant.get("rsids"),
        "an": an,
        "ac_hom": variant.get("ac_hom"),
        "ac_het": variant.get("ac_het"),
        "af_hom": _ratio(variant.get("ac_hom"), an),
        "af_het": _ratio(variant.get("ac_het"), an),
        "ac_hom_mnv": variant.get("ac_hom_mnv"),
        "excluded_ac": variant.get("excluded_ac"),
        "max_heteroplasmy": variant.get("max_heteroplasmy"),
        "filters": variant.get("filters"),
        "flags": variant.get("flags"),
        "haplogroup_defining": variant.get("haplogroup_defining"),
        "mitotip_score": variant.get("mitotip_score"),
        "mitotip_trna_prediction": variant.get("mitotip_trna_prediction"),
        "pon_mt_trna_prediction": variant.get("pon_mt_trna_prediction"),
        "pon_ml_probability_of_pathogenicity": variant.get(
            "pon_ml_probability_of_pathogenicity"
        ),
        "populations": populations,
        **summarise_population_levels(populations),
        "genome": None,
        "exome": None,
        "callset": "mitochondrial",
        "reference_genome": variant.get("reference_genome") or _DEFAULT_ASSEMBLY,
        "dataset_note": _MITOCHONDRIAL_NOTE,
    }


# chr7:g.140753336A>T. Its position is in the dataset's own assembly.
_GENOMIC_HGVS = re.compile(
    r"(?:chr)?([0-9]{1,2}|X|Y|M|MT):g\.(\d+)([ACGT])>([ACGT])", re.IGNORECASE
)

# Where to send a caller for the callset the selected dataset does not carry.
_CALLSET_ALTERNATIVES = {
    "exome": "dataset='gnomad_r4' (GRCh38) or dataset='gnomad_r2_1' (GRCh37)",
    "genome": "dataset='gnomad_r4' or dataset='gnomad_r3' (GRCh38)",
}


def _dataset_family(dataset: Optional[str]) -> Tuple[str, Optional[Tuple[str, ...]]]:
    """Return (reference assembly, callsets carried) for a gnomAD dataset id."""
    key = (dataset or "").lower()
    for prefix, assembly, callsets in _DATASET_FAMILIES:
        if key.startswith(prefix):
            return assembly, callsets
    return _DEFAULT_ASSEMBLY, None


def resolve_dataset_assembly(dataset: Optional[str]) -> str:
    """Map a gnomAD dataset id to the reference assembly it is built on."""
    return _dataset_family(dataset)[0]


def _reports_null(payload: Any, key: str) -> bool:
    """True when the payload sets `key` to null, at the root or one node down.

    gnomAD nests the record under its query field (``{"variant": {...}}``), so a
    single extra level is all that is ever needed.
    """
    if not isinstance(payload, dict):
        return False
    nodes = [payload, *(v for v in payload.values() if isinstance(v, dict))]
    return any(key in node and node[key] is None for node in nodes)


def _missing_callset_note(dataset: Optional[str], payload: Any) -> Optional[str]:
    """Explain a null callset that is structural rather than an observation.

    Only the single-component callsets can reach a note: v3 carries genomes and
    ExAC carries exomes, while v2.1 and v4 carry both and so never have a
    structurally absent one.
    """
    callsets = _dataset_family(dataset)[1]
    if not callsets:
        return None
    absent = next((k for k in _CALLSET_ALTERNATIVES if k not in callsets), None)
    if absent is None or not _reports_null(payload, absent):
        return None
    return (
        f"Dataset '{dataset}' is a {callsets[0]}-only callset with no {absent} "
        f"component, so `{absent}` is null for every variant in it. That means "
        f"'not present in this callset', NOT 'not observed'. For {absent} allele "
        f"counts query {_CALLSET_ALTERNATIVES[absent]}."
    )


_CONSTRAINT_KEYS = (
    "gnomad_constraint",
    "exac_constraint",
    "mitochondrial_constraint",
)


def _note_absent_constraints(result: Dict[str, Any]) -> None:
    """Say plainly when gnomAD scored a gene under none of its constraint keys.

    gnomAD scores mtDNA genes under `mitochondrial_constraint`, never under
    `gnomad_constraint`/`exac_constraint`, which the query used to ask for
    alone. MT-ND4 came back `success` with both nuclear blocks null -- read as
    "unconstrained" when gnomAD in fact scores it at oe_lof_upper 0.022, among
    the most LoF-intolerant genes there are. Now that all three are requested,
    an all-null answer is a real absence, so name it as one rather than
    leaving nulls to be misread.
    """
    gene = (result.get("data") or {}).get("gene")
    if not isinstance(gene, dict):
        return
    if any(gene.get(key) for key in _CONSTRAINT_KEYS):
        return
    result["note"] = (
        f"gnomAD returned no constraint metrics for {result.get('gene_symbol')} "
        f"under any of {', '.join(_CONSTRAINT_KEYS)}. This means gnomAD has not "
        f"scored the gene, not that the gene is unconstrained."
    )


def describe_dataset(
    dataset: Optional[str], payload: Any = None, assembly: Optional[str] = None
) -> Dict[str, Any]:
    """Build the provenance block echoed on every dataset-backed response.

    Always reports `dataset` and `reference_genome` -- including when the caller
    omitted `dataset` and silently received the tool's default -- plus a
    `dataset_note` whenever the payload's null callset is a property of the
    callset rather than of the variant.

    `assembly` is the reference genome the query actually sent, for the queries
    that carry one of their own (gnomad_get_region does). It wins over the
    lookup table: reporting an inference in preference to the value that was
    transmitted is the very thing this disclosure exists to prevent. gnomAD
    rejects a mismatched pair with HTTP 500 (confirmed live: dataset=gnomad_r2_1
    with reference_genome=GRCh38, and gnomad_r3 with GRCh37, both 500 while the
    matching pairs succeed), so the two agree on every response that gets here.
    """
    block: Dict[str, Any] = {
        "dataset": dataset,
        "reference_genome": assembly or resolve_dataset_assembly(dataset),
    }
    note = _missing_callset_note(dataset, payload)
    if note:
        block["dataset_note"] = note
    return block


def payload_reference_genome(payload: Any) -> Optional[str]:
    """Return gnomAD's own `reference_genome`, if the payload carries one.

    The dataset-scoped queries infer the assembly from the callset id, but the
    feature queries have no dataset at all -- they take a `reference_genome`
    argument directly. For those, the assembly does not have to be inferred or
    hard-coded: the API states it itself. Introspecting the live schema
    (``{__type(name: "Gene"){fields{name}}}``) shows `reference_genome` as the
    first field of both `Gene` and `Transcript`, so the query asks for it and
    this reads it back. `GeneSearchResult` exposes only `ensembl_id`,
    `ensembl_version` and `symbol`, so a gene search has to fall back to the
    value the request transmitted -- still the value in play, not a guess.

    gnomAD nests each record under its query field (``{"gene": {...}}``), so one
    level down is all that is ever needed.
    """
    if not isinstance(payload, dict):
        return None
    for node in payload.values():
        if isinstance(node, dict) and isinstance(node.get("reference_genome"), str):
            return node["reference_genome"]
    return None


class gnomADGraphQLTool(BaseTool):
    """Base class for gnomAD GraphQL API tools."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_url = "https://gnomad.broadinstitute.org/api"
        # Prefer JSON-driven query definitions. Support both legacy top-level
        # `query_schema` and `fields.query_schema`.
        fields_cfg = tool_config.get("fields", {}) or {}
        self.query_schema = tool_config.get("query_schema") or fields_cfg.get(
            "query_schema", ""
        )
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "ToolUniverse/1.0",
            }
        )
        self.timeout = 30

    @staticmethod
    def _in_gnomad_terms(query: str, variables: Dict[str, Any]) -> tuple:
        """Ask for a variant the way it was given: by rsID or by HGVS position.

        gnomAD takes an rsID, but as another argument of the same field, and
        reads chrom, position and alleles with any separator except HGVS's.
        """
        variant = str(variables.get("variantId") or "").strip()
        if re.fullmatch(r"rs\d+", variant, re.IGNORECASE):
            query = query.replace("variantId: $variantId", "rsid: $variantId")
            return query, {**variables, "variantId": variant.lower()}
        hgvs = _GENOMIC_HGVS.fullmatch(variant)
        if hgvs:
            return query, {**variables, "variantId": "-".join(hgvs.groups())}
        return query, variables

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute this tool's GraphQL query with the given variables."""
        return self.execute(self.query_schema, arguments)

    def mitochondrial_variant(
        self, mito_variant_id: str, dataset: str, nest_under: Optional[str] = None
    ) -> Dict[str, Any]:
        """Answer an mtDNA variant from gnomAD's separate mitochondrial query."""
        if str(dataset or "").lower() not in _MITOCHONDRIAL_DATASETS:
            return _mitochondrial_dataset_error(dataset)
        result = self.execute(
            _MITOCHONDRIAL_QUERY,
            {"variantId": mito_variant_id, "dataset": dataset},
            null_data_is_absence=True,
        )
        variant = (result.get("data") or {}).get("mitochondrial_variant")
        if result.get("status") != "success":
            # Only gnomAD saying "Variant not found" (HTTP 200 with a GraphQL
            # error) means the variant is absent. A 500, a timeout or an HTML
            # body must stay the error it is, or a failed request reads as
            # "gnomAD does not hold this variant".
            if "variant not found" not in str(result.get("error", "")).lower():
                return result
            variant = None
        if not variant:
            return {
                "status": "error",
                "error": (
                    f"No mitochondrial variant '{mito_variant_id}' in dataset "
                    f"'{dataset}'"
                ),
                "url": result.get("url"),
                "data": None,
            }
        record = build_mitochondrial_record(variant)
        provenance = {
            "dataset": dataset,
            "reference_genome": record.pop("reference_genome"),
            "dataset_note": record.pop("dataset_note"),
        }
        # `nest_under` keeps each tool's own answer shape: gnomad_get_variant
        # returns the record under `data.variant`, the populations tool flat.
        data = (
            {nest_under: record, **provenance}
            if nest_under
            else {**record, **provenance}
        )
        return {"status": "success", "data": data, "url": result.get("url")}

    def execute(
        self,
        query: str,
        variables: Dict[str, Any],
        null_data_is_absence: bool = False,
    ) -> Dict[str, Any]:
        """POST one GraphQL query and normalise gnomAD's answer."""
        query, variables = self._in_gnomad_terms(query, variables)
        try:
            response = self.session.post(
                self.endpoint_url,
                json={"query": query, "variables": variables},
                timeout=self.timeout,
            )
            status_code = getattr(response, "status_code", None)
            response.raise_for_status()
            result = response.json()

            # GraphQL errors are returned with HTTP 200; surface them to users.
            errors = result.get("errors")
            if errors:
                first = errors[0] if isinstance(errors, list) and errors else None
                msg = first.get("message") if isinstance(first, dict) else None
                msg = msg or "gnomAD GraphQL query returned errors"
                if msg.startswith("Multiple variants found"):
                    msg = (
                        f"{variables.get('variantId')} names more than one variant in "
                        "gnomAD, one per alternate allele. List them with "
                        "gnomad_search_variants and pass one variant_id."
                    )
                elif msg == "Invalid variant ID":
                    msg = (
                        f"'{variables.get('variantId')}' is not a variant gnomAD can "
                        "read. Use chromosome-position-ref-alt (7-140753336-A-T), "
                        "chr7:g.140753336A>T or an rsID."
                    )
                return {
                    "status": "error",
                    "error": msg,
                    "url": getattr(response, "url", self.endpoint_url),
                    "status_code": status_code,
                    "detail": errors[:3],
                    "data": None,
                }

            data = result.get("data")
            # A null field is gnomAD saying "no such record". The caller decides
            # whether that is an error ("No data returned") or an absence it will
            # word itself.
            if null_data_is_absence and isinstance(data, dict):
                return {
                    "status": "success",
                    "data": data,
                    "url": getattr(response, "url", self.endpoint_url),
                }
            if not data or all(not v for v in data.values()):
                return {
                    "status": "error",
                    "error": "No data returned from gnomAD API",
                    "url": getattr(response, "url", self.endpoint_url),
                    "status_code": status_code,
                    "data": None,
                }

            return {
                "status": "success",
                "data": data,
                "url": getattr(response, "url", self.endpoint_url),
            }

        except requests.exceptions.HTTPError as e:
            resp = getattr(e, "response", None)
            return {
                "status": "error",
                "error": (
                    f"gnomAD API returned HTTP {getattr(resp, 'status_code', None)}"
                ),
                "url": getattr(resp, "url", self.endpoint_url),
                "status_code": getattr(resp, "status_code", None),
                "detail": (getattr(resp, "text", "") or "")[:500] or None,
                "data": None,
            }
        except (requests.exceptions.RequestException, ValueError) as e:
            return {
                "status": "error",
                "error": f"gnomAD GraphQL request failed: {str(e)}",
                "url": self.endpoint_url,
                "status_code": None,
                "detail": None,
                "data": None,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"gnomAD GraphQL request failed: {str(e)}",
                "url": self.endpoint_url,
                "status_code": None,
                "detail": None,
                "data": None,
            }


@register_tool("gnomADGraphQLQueryTool")
class gnomADGraphQLQueryTool(gnomADGraphQLTool):
    """
    Generic gnomAD GraphQL tool driven by JSON config.

    Config fields supported:

    - fields.query_schema: GraphQL query string
    - fields.variable_map: map tool argument names -> GraphQL variable names
    - fields.default_variables: default GraphQL variable values
    - fields.derived_variables: GraphQL variables computed from another
      variable via a lookup table, e.g.::

          {"svDataset": {"from": "reference_genome",
                         "map": {"GRCh37": "gnomad_sv_r2_1",
                                 "GRCh38": "gnomad_sv_r4"},
                         "default": "gnomad_sv_r4"}}

      When the source value is free-form rather than an enum, `patterns`
      matches it against regular expressions in order instead, e.g.::

          {"svDataset": {"from": "variant_id",
                         "patterns": [{"match": "^[A-Za-z]+_[0-9XY]+_[0-9]+$",
                                       "value": "gnomad_sv_r2_1"}],
                         "default": "gnomad_sv_r4"}}

      `map` is consulted first, then `patterns`, then `default`.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields_cfg = tool_config.get("fields", {}) or {}
        self.fields_cfg = fields_cfg
        self.variable_map = fields_cfg.get("variable_map", {}) or {}
        self.default_variables = fields_cfg.get("default_variables", {}) or {}
        self.derived_variables = fields_cfg.get("derived_variables", {}) or {}

    @staticmethod
    def _name_the_dataset_in_an_absence(
        result: Dict[str, Any], variables: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Say which callset a variant is missing from.

        gnomAD answers a bare "Variant not found", which reads as "not in
        gnomAD" even when only the selected callset lacks it: BRAF V600E
        (7-140753336-A-T) is in gnomad_r4 with ac=2/an=1,460,618 in the exomes
        and not in gnomad_r3, and a GRCh37 id is never in a GRCh38 callset.
        For clinical interpretation that difference is the whole answer.
        """
        if result.get("status") == "success":
            return result
        if "variant not found" not in str(result.get("error", "")).lower():
            return result
        dataset = variables.get("dataset")
        if not dataset:
            return result
        assembly = resolve_dataset_assembly(dataset)
        other = "gnomad_r2_1 (GRCh37)" if assembly == "GRCh38" else "gnomad_r4 (GRCh38)"
        variant_id = variables.get("variantId") or variables.get("variant_id") or ""
        result = dict(result)
        result["error"] = (
            f"Variant {variant_id} is not in gnomAD dataset '{dataset}' "
            f"({assembly}). gnomAD holds a variant only in the callsets it was "
            f"called in, and only under coordinates of that build: if the "
            f"identifier is on the other build, try dataset={other}."
        )
        if re.fullmatch(r"\s*rs\d+\s*", str(variant_id), re.IGNORECASE):
            result["error"] += (
                " gnomAD does not look up mitochondrial variants by rsID: pass "
                "those by position (M-3243-A-G or m.3243A>G)."
            )
        result["dataset"] = dataset
        result["reference_genome"] = assembly
        return result

    @staticmethod
    def _match_patterns(patterns: Any, source_value: Any) -> Any:
        """Return the value of the first regex rule matching `source_value`."""
        if not isinstance(patterns, list) or not isinstance(source_value, str):
            return None
        for rule in patterns:
            if not isinstance(rule, dict):
                continue
            expression = rule.get("match")
            if expression and re.search(expression, source_value):
                return rule.get("value")
        return None

    def _apply_derived_variables(self, variables: Dict[str, Any]) -> None:
        """Fill in variables computed from another variable's value.

        A derived variable is only applied when the caller did not supply it
        explicitly, so an explicit value always wins over the lookup table.
        """
        for name, rule in self.derived_variables.items():
            if name in variables or not isinstance(rule, dict):
                continue
            source = rule.get("from")
            source_value = variables.get(self.variable_map.get(source, source))
            value = (rule.get("map") or {}).get(source_value)
            if value is None:
                value = self._match_patterns(rule.get("patterns"), source_value)
            if value is None:
                value = rule.get("default")
            if value is not None:
                variables[name] = value

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        # mtDNA lives behind a different query; route before building variables.
        if self.fields_cfg.get("mitochondrial_variants"):
            mito_id = mitochondrial_variant_id((arguments or {}).get("variant_id"))
            if mito_id:
                dataset = (arguments or {}).get(
                    "dataset"
                ) or self.default_variables.get("dataset")
                return self.mitochondrial_variant(mito_id, dataset, "variant")

        # Merge defaults + map argument names to GraphQL variables
        variables: Dict[str, Any] = dict(self.default_variables)
        for k, v in (arguments or {}).items():
            if v is None:
                continue
            variables[self.variable_map.get(k, k)] = v
        self._apply_derived_variables(variables)
        result = super().run(variables)
        result = self._name_the_dataset_in_an_absence(result, variables)
        # Disclose the callset that answered. `svDataset` is covered too because
        # the SV tools derive it rather than taking it from the caller, so it is
        # the least visible dataset choice in the family.
        dataset = variables.get("dataset") or variables.get("svDataset")
        data = result.get("data")
        if dataset and isinstance(data, dict):
            data.update(
                describe_dataset(dataset, data, variables.get("referenceGenome"))
            )
        elif isinstance(data, dict):
            # `gnomad_get_gene`, `gnomad_get_transcript` and `gnomad_search_genes`
            # are the family's only queries with no dataset, so the disclosure
            # above never reached them -- yet they return `chrom`/`start`/`stop`
            # and said nothing about the frame those are in. The gap is not
            # cosmetic: BRCA2 comes back as 13:32,315,086-32,400,268 under the
            # GRCh38 default and 13:32,889,611-32,973,805 under GRCh37, a 574 kb
            # shift, and a gene search returns ensembl_version 17 vs 10 for the
            # same accession. Reported here as `reference_genome`, the same key
            # and the same top-of-`data` placement the dataset-scoped siblings
            # use, so one reading habit works across the family.
            assembly = payload_reference_genome(data) or variables.get(
                "referenceGenome"
            )
            if assembly:
                data["reference_genome"] = assembly
        return result


@register_tool("gnomADGetVariantPopulations")
class gnomADGetVariantPopulations(gnomADGraphQLTool):
    """
    Get per-ancestry (population-stratified) allele frequencies for a variant.

    The gnomAD API returns per-population `ac` and `an` only; this tool computes
    `af = ac / an` (guarding `an == 0` -> `af = None`) and separates the rows by
    genome vs exome callset.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        if not self.query_schema:
            self.query_schema = (
                "query($variantId: String!, $dataset: DatasetId!) { "
                "variant(variantId: $variantId, dataset: $dataset) { "
                "variant_id chrom pos ref alt rsid flags "
                "genome { ac an homozygote_count hemizygote_count filters flags "
                "populations { id ac an homozygote_count hemizygote_count } } "
                "exome { ac an homozygote_count hemizygote_count filters flags "
                "populations { id ac an homozygote_count hemizygote_count } } "
                "joint { ac an homozygote_count hemizygote_count filters "
                "populations { id ac an homozygote_count hemizygote_count } } } }"
            )

    @staticmethod
    def _compute_af(ac, an):
        """Return ac/an, or None when an is missing/zero."""
        if not an:  # covers None and 0
            return None
        return ac / an

    def _build_callset(self, callset):
        """Build a callset summary (overall af + per-population rows).

        Carries the QC context alongside every frequency. `filters` is the one
        that changes an interpretation: an empty list is a PASS, a non-empty one
        (``["AC0"]``, ``["AS_VQSR"]``, ...) means the allele counts came from a
        variant that failed quality control, so the per-ancestry af it sits
        beside is not to be read at face value. `homozygote_count` /
        `hemizygote_count` are reported per callset and per ancestry because a
        recessive-disease interpretation turns on whether a population has any
        homozygotes, which an ac/an pair alone cannot show.
        """
        if not callset:
            return None
        populations = []
        for pop in callset.get("populations") or []:
            ac = pop.get("ac")
            an = pop.get("an")
            populations.append(
                {
                    "id": pop.get("id"),
                    # WHICH population this is, and at which level. The id alone
                    # is an opaque code on one of four different axes; see
                    # describe_population_id.
                    **describe_population_id(pop.get("id")),
                    "ac": ac,
                    "an": an,
                    "af": self._compute_af(ac, an),
                    "homozygote_count": pop.get("homozygote_count"),
                    "hemizygote_count": pop.get("hemizygote_count"),
                }
            )
        return {
            "ac": callset.get("ac"),
            "an": callset.get("an"),
            "af": self._compute_af(callset.get("ac"), callset.get("an")),
            "homozygote_count": callset.get("homozygote_count"),
            "hemizygote_count": callset.get("hemizygote_count"),
            "filters": callset.get("filters"),
            "flags": callset.get("flags"),
            "populations": populations,
            **summarise_population_levels(populations),
        }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch a variant's per-ancestry allele frequencies."""
        arguments = arguments or {}
        variant_id = arguments.get("variant_id")
        if not variant_id:
            return {"status": "error", "error": "variant_id is required", "data": None}

        dataset = arguments.get("dataset") or "gnomad_r4"
        mito_id = mitochondrial_variant_id(variant_id)
        if mito_id:
            return self.mitochondrial_variant(mito_id, dataset)
        graphql_args = {"variantId": variant_id, "dataset": dataset}

        result = super().run(graphql_args)
        if result.get("status") != "success":
            return result

        variant = (result.get("data") or {}).get("variant")
        if not variant:
            return {
                "status": "error",
                "error": f"No variant found for variant_id '{variant_id}' in dataset '{dataset}'",
                "url": result.get("url"),
                "data": None,
            }

        data = {
            "variant_id": variant.get("variant_id"),
            "chrom": variant.get("chrom"),
            "pos": variant.get("pos"),
            "ref": variant.get("ref"),
            "alt": variant.get("alt"),
            "rsid": variant.get("rsid"),
            "flags": variant.get("flags"),
            "genome": self._build_callset(variant.get("genome")),
            "exome": self._build_callset(variant.get("exome")),
            # gnomAD v4's joint callset: the exomes and genomes called
            # together, the frequency gnomAD's own v4 variant page reports. It
            # carries two things neither block has: a jointly computed faf95
            # (the ACMG BA1/BS1 filtering allele frequency gnomAD's v4 page
            # quotes) and its own `filters`. On GJB2 c.35delG (13-20189546-AC-A)
            # and APOE rs7412 both callsets pass QC while joint is flagged
            # `discrepant_frequencies` -- gnomAD saying the exome and genome
            # frequencies disagree, which was invisible from the two blocks.
            # Null for every dataset before v4, which had no joint call.
            "joint": self._build_callset(variant.get("joint")),
        }
        # This tool defaults to gnomad_r4 while gnomad_get_variant defaults to
        # gnomad_r3, so the two disagree on the same variant by design. The
        # dataset id was always reported here; the assembly and the structural
        # null now come with it.
        data.update(describe_dataset(dataset, data))

        return {
            "status": "success",
            "data": data,
            "url": result.get("url"),
        }


@register_tool("gnomADGetGeneConstraints")
class gnomADGetGeneConstraints(gnomADGraphQLTool):
    """Get gene constraint metrics from gnomAD."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # Set default query schema if not provided in config
        if not self.query_schema:
            self.query_schema = """
query GeneConstraints(
  $geneSymbol: String!,
  $referenceGenome: ReferenceGenomeId!
) {
  gene(gene_symbol: $geneSymbol, reference_genome: $referenceGenome) {
    symbol
    gene_id
    exac_constraint {
      exp_lof
      obs_lof
      pLI
      exp_mis
      obs_mis
      exp_syn
      obs_syn
    }
    gnomad_constraint {
      exp_lof
      obs_lof
      oe_lof
      pLI
      exp_mis
      obs_mis
      oe_mis
      exp_syn
      obs_syn
      oe_syn
    }
    mitochondrial_constraint {
      __typename
      ... on ProteinMitochondrialGeneConstraint {
        exp_lof
        obs_lof
        oe_lof
        oe_lof_upper
      }
      ... on RNAMitochondrialGeneConstraint {
        observed
        expected
        oe
        oe_upper
      }
    }
  }
}
"""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene constraints."""
        gene_symbol = arguments.get("gene_symbol", "")
        if not gene_symbol:
            return {"status": "error", "error": "gene_symbol is required"}

        reference_genome = arguments.get("reference_genome") or "GRCh38"

        # Convert tool args to GraphQL variables
        graphql_args = {
            "geneSymbol": gene_symbol,
            "referenceGenome": reference_genome,
        }

        result = super().run(graphql_args)

        # Add gene_symbol to result for reference
        if result.get("status") == "success":
            result["gene_symbol"] = gene_symbol
            _note_absent_constraints(result)

        return result
