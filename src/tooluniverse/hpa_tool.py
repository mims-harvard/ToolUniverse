# hpa_tool.py

import csv
import io
import re
import statistics
import requests
import xml.etree.ElementTree as ET
from typing import Dict, Any, List, NamedTuple, Optional, Tuple
from .base_tool import BaseTool
from .identifier_spelling import without_ensembl_version
from .tool_registry import register_tool
from .utils import error_payload, hoist_error

HPA_SEARCH_API = "https://www.proteinatlas.org/api/search_download.php"
HPA_BASE = "https://www.proteinatlas.org"
HPA_JSON_API_TEMPLATE = "https://www.proteinatlas.org/{ensembl_id}.json"
HPA_XML_API_TEMPLATE = "https://www.proteinatlas.org/{ensembl_id}.xml"

# ---------------------------------------------------------------------------
# HPA download-column catalogue
# ---------------------------------------------------------------------------
# search_download.php SILENTLY DROPS any column code it does not recognise: an
# unknown code and a gene with no data produce byte-identical responses. Every
# code below is an exact `data-abbr` value scraped from
# https://www.proteinatlas.org/search and re-verified against the live API.
# Do not invent codes here -- a wrong one is indistinguishable from "no data"
# and gets blamed on the caller's input.
#
# Fix-R31: several previously-mapped names had no matching column, e.g.
#   ?columns=g,eg,t_RNA_skin,t_RNA_skin_1,t_RNA_liver  ->
#   {"Gene":"NCSTN","Tissue RNA - liver [nTPM]":"48.9",
#    "Tissue RNA - skin 1 [nTPM]":"34.4"}       <- no "skin" key at all
# so 'skin' was reported as an unrecognised tissue name for every gene that is
# not skin-enriched. Likewise `rnascm`/`rnablm` are not column codes at all
# (the real ones are `rnascsm`/`rnabcsm`), so source_type single_cell and blood
# never returned anything.

# t_RNA_<x> -> "Tissue RNA - <x> [nTPM]" (consensus tissue panel, 51 tissues)
HPA_TISSUE_RNA_COLUMNS = (
    "adipose_tissue",
    "adrenal_gland",
    "amygdala",
    "appendix",
    "basal_ganglia",
    "blood_vessel",
    "bone_marrow",
    "breast",
    "cerebellum",
    "cerebral_cortex",
    "cervix",
    "choroid_plexus",
    "colon",
    "duodenum",
    "endometrium_1",
    "epididymis",
    "esophagus",
    "fallopian_tube",
    "gallbladder",
    "heart_muscle",
    "hippocampal_formation",
    "hypothalamus",
    "kidney",
    "liver",
    "lung",
    "lymph_node",
    "midbrain",
    "ovary",
    "pancreas",
    "parathyroid_gland",
    "pituitary_gland",
    "placenta",
    "prostate",
    "rectum",
    "retina",
    "salivary_gland",
    "seminal_vesicle",
    "skeletal_muscle",
    "skin_1",
    "small_intestine",
    "smooth_muscle",
    "spinal_cord",
    "spleen",
    "stomach_1",
    "testis",
    "thymus",
    "thyroid_gland",
    "tongue",
    "tonsil",
    "urinary_bladder",
    "vagina",
)

# brain_RNA_<x> -> "Brain RNA - <x> [nTPM]"
HPA_BRAIN_RNA_COLUMNS = (
    "amygdala",
    "basal_ganglia",
    "cerebellum",
    "cerebral_cortex",
    "choroid_plexus",
    "hippocampal_formation",
    "hypothalamus",
    "medulla_oblongata",
    "midbrain",
    "pons",
    "spinal_cord",
    "thalamus",
    "white_matter",
)

# blood_RNA_<x> -> "Blood RNA - <x> [nTPM]".  HPA's blood atlas publishes
# immune cell *subsets*; there is no aggregate "T-cell"/"B-cell"/"monocyte"
# column, hence the fan-out aliases below.
HPA_BLOOD_RNA_COLUMNS = (
    "basophil",
    "classical_monocyte",
    "eosinophil",
    "gdT-cell",
    "intermediate_monocyte",
    "MAIT_T-cell",
    "memory_B-cell",
    "memory_CD4_T-cell",
    "memory_CD8_T-cell",
    "myeloid_DC",
    "naive_B-cell",
    "naive_CD4_T-cell",
    "naive_CD8_T-cell",
    "neutrophil",
    "NK-cell",
    "non-classical_monocyte",
    "plasmacytoid_DC",
    "T-reg",
    "total_PBMC",
)

# sc_RNA_<x> -> "Single Cell Type RNA - <x> [nCPM]".  Note the unit: single
# cell data is nCPM, NOT nTPM.  Codes are case-sensitive (sc_RNA_hepatocytes
# is dropped, sc_RNA_Hepatocytes is not).
HPA_SINGLE_CELL_RNA_COLUMNS = (
    "Adipocytes",
    "Adrenal_cortex_cells",
    "Adrenal_medulla_cells",
    "Alveolar_cells_type_1",
    "Alveolar_cells_type_2",
    "Astrocytes",
    "B-cells",
    "Basal_keratinocytes",
    "Basal_prostatic_cells",
    "Bergmann_glia",
    "Brain_excitatory_neurons",
    "Brain_inhibitory_neurons",
    "Breast_hormone-responsive_cells",
    "Breast_lactating_cells",
    "Breast_myoepithelial_cells",
    "Breast_secretory_cells",
    "Cardiomyocytes",
    "cDC",
    "Cholangiocytes",
    "Choroid_plexus_epithelial_cells",
    "Colonocytes",
    "Cone_photoreceptor_cells",
    "Conjunctival_goblet_cells",
    "Corticotrophs",
    "Cytotrophoblasts",
    "Decidual_stromal_cells",
    "Differentiating_spermatogonia",
    "Distal_convoluted_tubule_cells",
    "Early_primary_spermatocytes",
    "Early_spermatids",
    "Endometrial_ciliated_cells",
    "Endometrial_glandular_cells",
    "Endometrial_luminal_cells",
    "Endometrial_secretory_cells",
    "Endometrial_stromal_cells",
    "Enteric_stem_cells",
    "Enteric_transient_amplifying_cells",
    "Enterocytes",
    "Ependymal_cells",
    "Epicardial_cells",
    "Epididymal_basal_cells",
    "Epididymal_clear_cells",
    "Epididymal_efferent_duct_absorptive_cells",
    "Epididymal_efferent_duct_ciliated_cells",
    "Epididymal_principal_cells",
    "Erythrocyte_progenitors",
    "Erythrocytes",
    "Esophageal_apical_cells",
    "Esophageal_basal_cells",
    "Esophageal_suprabasal_cells",
    "Extravillous_trophoblasts",
    "Fallopian_secretory_cells",
    "Fallopian_tube_ciliated_cells",
    "Fibro-adipogenic_progenitors",
    "Fibroblasts",
    "Foveolar_cells",
    "Gastric_chief_cells",
    "Gastric_progenitor_cells",
    "Goblet_cells",
    "Gonadotrophs",
    "Granulosa_cells",
    "Hematopoietic_stem_cells",
    "Hepatic_stellate_cells",
    "Hepatocytes",
    "Hofbauer_cells",
    "Innate_lymphoid_cells",
    "Kupffer_cells",
    "Lacrimal_acinar_cells",
    "Lactotrophs",
    "Late_primary_spermatocytes",
    "Late_spermatids",
    "Leydig_cells",
    "Loop_of_henle_epithelial_cells",
    "Lymphatic_endothelial_cells",
    "Macrophages",
    "Mast_cells",
    "Medullary_thymic_epithelial_cells",
    "Megakaryocyte-Erythroid_progenitors",
    "Megakaryocyte_progenitors",
    "Megakaryocytes",
    "Melanocytes",
    "Mesothelial_cells",
    "Microglia",
    "Migrating_cytotrophoblasts",
    "Monocyte_progenitors",
    "monocytes",
    "Mucous_neck_cells",
    "Müller_glia",
    "Myonuclei",
    "Myosatellite_cells",
    "Neuroendocrine_cells",
    "Neutrophil_progenitors",
    "Neutrophils",
    "NK-cells",
    "Ocular_epithelial_cells",
    "Oligodendrocyte_progenitor_cells",
    "Oligodendrocytes",
    "Oocytes",
    "Other_brain_neurons",
    "Ovarian_stromal_cells",
    "Pancreatic_acinar_cells",
    "Pancreatic_duct_cells",
    "Pancreatic_islet_cells",
    "Paneth_cells",
    "Papillary_tip_epithelial_cells",
    "Parietal_cells",
    "pDCs",
    "Pericytes",
    "Peritubular_myoid_cells",
    "Pituicytes/FSCs",
    "Pituitary_stem_cells",
    "Plasma_cells",
    "Platelets",
    "Podocytes",
    "Prostatic_club_cells",
    "Prostatic_glandular_cells",
    "Prostatic_hillock_cells",
    "Proximal_tubule_cells",
    "Renal_collecting_duct_intercalated_cells",
    "Renal_collecting_duct_principal_cells",
    "Renal_connecting_tubule_cells",
    "Respiratory_basal_cells",
    "Respiratory_ciliated_cells",
    "Respiratory_deuterosomal_cells",
    "Respiratory_ionocytes",
    "Respiratory_secretory_cells",
    "Retinal_amacrine_cells",
    "Retinal_bipolar_cells",
    "Retinal_ganglion_cells",
    "Retinal_horizontal_cells",
    "Retinal_pigment_epithelial_cells",
    "Rod_photoreceptor_cells",
    "Salivary_acinar_cells",
    "Salivary_basal_cells",
    "Salivary_duct_cells",
    "Salivary_ionocytes",
    "Salivary_myoepithelial_cells",
    "Schwann_cells",
    "Sertoli_cells",
    "Smooth_muscle_cells",
    "Somatotrophs",
    "Submucosal_glandular_cells",
    "Suprabasal_keratinocytes",
    "Syncytiotrophoblasts",
    "T-cells",
    "Thymic_myoid_cells",
    "Thymocytes",
    "Thyrotrophs",
    "Transitional_alveolar_cells",
    "Tuft_cells",
    "Undifferentiated_spermatogonia",
    "Urothelial_cells",
    "Vascular_endothelial_cells",
    "Vascular_smooth_muscle_cells",
)


def hpa_slug(name: Any) -> str:
    """Normalise a tissue/cell-type name or column suffix to a comparison key.

    'Skin 1' / 'skin_1' -> 'skin_1'; 'T-reg' -> 't_reg'; 'Muller glia' and
    'Müller_glia' both collapse to 'm_ller_glia'.
    """
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def _column_alias_map(
    columns: tuple[str, ...],
    extra: dict[str, list[str]] | None = None,
    singularize: bool = False,
) -> dict[str, list[str]]:
    """Build {caller-supplied name -> [exact HPA column suffixes]}.

    Every column is registered under its own slug. `singularize` additionally
    registers a singular alias for plural columns ('Hepatocytes' ->
    'hepatocyte'), which is only sensible for the single cell catalogue.
    `extra` adds hand-written aliases and always wins.
    """
    aliases: dict[str, list[str]] = {}
    for column in columns:
        aliases.setdefault(hpa_slug(column), [column])
    if singularize:
        for column in columns:
            slug = hpa_slug(column)
            if slug.endswith("s") and not slug.endswith("ss"):
                aliases.setdefault(slug[:-1], [column])
    for name, targets in (extra or {}).items():
        aliases[hpa_slug(name)] = list(targets)
    return aliases


# Names HPA once published (or that callers reasonably try) for which HPA has
# NO RNA column at all -- verified live: every one of
# t_RNA_bronchus / t_RNA_nasopharynx / t_RNA_oral_mucosa / t_RNA_soft_tissue /
# brain_RNA_brainstem is dropped from the response. Reporting them as valid
# source names produced a permanent, unexplained "N/A".
HPA_UNAVAILABLE_SOURCES = {
    "tissue": {
        "bronchus": "HPA covers bronchus only in its protein/IHC tissue atlas; there is no consensus RNA nTPM column for it. Closest RNA tissues: 'lung'.",
        "nasopharynx": "HPA covers nasopharynx only in its protein/IHC tissue atlas; there is no consensus RNA nTPM column for it.",
        "oral_mucosa": "HPA covers oral mucosa only in its protein/IHC tissue atlas; there is no consensus RNA nTPM column for it. Closest RNA tissues: 'esophagus', 'tongue'.",
        "soft_tissue": "HPA covers soft tissue only in its protein/IHC tissue atlas; there is no consensus RNA nTPM column for it. Closest RNA tissues: 'adipose_tissue', 'smooth_muscle'.",
    },
    "brain": {
        "brainstem": "HPA's brain atlas has no 'brainstem' column; query its components instead: 'medulla_oblongata', 'pons', 'midbrain'.",
    },
    "blood": {},
    "single_cell": {},
}

HPA_TISSUE_COLUMN_ALIASES = _column_alias_map(
    HPA_TISSUE_RNA_COLUMNS,
    {
        # HPA suffixes its two re-sampled tissues with "_1"; callers say the
        # bare organ name.
        "skin": ["skin_1"],
        "stomach": ["stomach_1"],
        "endometrium": ["endometrium_1"],
        "hippocampus": ["hippocampal_formation"],
        "heart": ["heart_muscle"],
        "muscle": ["skeletal_muscle"],
        "brain": ["cerebral_cortex"],
        "cortex": ["cerebral_cortex"],
        "fat": ["adipose_tissue"],
        "adrenal": ["adrenal_gland"],
        "thyroid": ["thyroid_gland"],
        "pituitary": ["pituitary_gland"],
        "parathyroid": ["parathyroid_gland"],
        "salivary": ["salivary_gland"],
        "bladder": ["urinary_bladder"],
        "oesophagus": ["esophagus"],
        "gut": ["small_intestine"],
    },
)

HPA_BRAIN_COLUMN_ALIASES = _column_alias_map(
    HPA_BRAIN_RNA_COLUMNS,
    {
        "hippocampus": ["hippocampal_formation"],
        "cortex": ["cerebral_cortex"],
        "striatum": ["basal_ganglia"],
    },
)

HPA_BLOOD_COLUMN_ALIASES = _column_alias_map(
    HPA_BLOOD_RNA_COLUMNS,
    {
        # No aggregate lineage columns exist -- fan out to the subsets HPA
        # actually publishes, most-representative first.
        "t_cell": [
            "T-reg",
            "naive_CD4_T-cell",
            "memory_CD4_T-cell",
            "naive_CD8_T-cell",
            "memory_CD8_T-cell",
            "MAIT_T-cell",
            "gdT-cell",
        ],
        "b_cell": ["naive_B-cell", "memory_B-cell"],
        "nk_cell": ["NK-cell"],
        "monocyte": [
            "classical_monocyte",
            "intermediate_monocyte",
            "non-classical_monocyte",
        ],
        "dendritic_cell": ["myeloid_DC", "plasmacytoid_DC"],
        "pbmc": ["total_PBMC"],
    },
)

HPA_SINGLE_CELL_COLUMN_ALIASES = _column_alias_map(
    HPA_SINGLE_CELL_RNA_COLUMNS,
    {
        "t_cell": ["T-cells"],
        "b_cell": ["B-cells"],
        "nk_cell": ["NK-cells"],
        "neuron": [
            "Brain_excitatory_neurons",
            "Brain_inhibitory_neurons",
            "Other_brain_neurons",
        ],
        "keratinocyte": ["Basal_keratinocytes", "Suprabasal_keratinocytes"],
        "dendritic_cell": ["cDC", "pDCs"],
    },
    singularize=True,
)

# source_type -> column prefix, unit, alias map and the canonical HPA names
# (used for error messages -- the alias map also holds synonyms and would make
# the list several times longer than the catalogue it describes).  The unit is
# HPA's, not a guess: sc_RNA_* columns are labelled [nCPM], the rest [nTPM].
HPA_SOURCE_COLUMNS: dict[str, dict[str, Any]] = {
    "tissue": {
        "prefix": "t_RNA_",
        "unit": "nTPM",
        "aliases": HPA_TISSUE_COLUMN_ALIASES,
        "canonical": HPA_TISSUE_RNA_COLUMNS,
    },
    "blood": {
        "prefix": "blood_RNA_",
        "unit": "nTPM",
        "aliases": HPA_BLOOD_COLUMN_ALIASES,
        "canonical": HPA_BLOOD_RNA_COLUMNS,
    },
    "brain": {
        "prefix": "brain_RNA_",
        "unit": "nTPM",
        "aliases": HPA_BRAIN_COLUMN_ALIASES,
        "canonical": HPA_BRAIN_RNA_COLUMNS,
    },
    "single_cell": {
        "prefix": "sc_RNA_",
        "unit": "nCPM",
        "aliases": HPA_SINGLE_CELL_COLUMN_ALIASES,
        "canonical": HPA_SINGLE_CELL_RNA_COLUMNS,
    },
}


# cell_RNA_<cancer type> -> one "Cell line RNA - <line> [nTPM]" column per cell
# line of that group. There is no column for a single cell line
# (cell_RNA_hela, cell_RNA_mcf7 ... are dropped by HPA), and none for RNA in
# patient tumours (cancer_RNA_* does not exist).
HPA_CELL_LINE_GROUPS = (
    "adrenocortical_cancer",
    "bile_duct_cancer",
    "bladder_cancer",
    "bone_cancer",
    "brain_cancer",
    "breast_cancer",
    "cervical_cancer",
    "colorectal_cancer",
    "esophageal_cancer",
    "gallbladder_cancer",
    "gastric_cancer",
    "head_and_neck_cancer",
    "kidney_cancer",
    "leukemia",
    "liver_cancer",
    "lung_cancer",
    "lymphoma",
    "myeloma",
    "neuroblastoma",
    "non-cancerous",
    "ovarian_cancer",
    "pancreatic_cancer",
    "prostate_cancer",
    "rhabdoid",
    "sarcoma",
    "skin_cancer",
    "testis_cancer",
    "thyroid_cancer",
    "uncategorized",
    "uterine_cancer",
)
HPA_ALL_CELL_LINE_COLUMNS = ",".join(f"cell_RNA_{g}" for g in HPA_CELL_LINE_GROUPS)

# Common short names whose HPA label has more than the short name in it.
HPA_CELL_LINE_ALIASES = {
    "ishikawa": "ishikawaheraklio02er",
    "jurkat": "jurkate61",
    "u251": "u251mg",
}

# Codes this module's own documentation once offered. HPA drops them.
HPA_RETIRED_COLUMN_CODES = {
    "e": "eg",
    "u": "up",
    "s": "scl",
    "rnat": "rnats",
    "rnablm": "rnabcsm",
    "rnabrm": "rnabrsm",
    "rnascm": "rnascsm",
}


def _squeezed(name: Any) -> str:
    """'MCF-7', 'mcf_7' and 'MCF7' all become 'mcf7'."""
    return re.sub(r"[^a-z0-9]+", "", str(name).lower())


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rna_values(row: Dict[str, Any], kind: str) -> Dict[str, Tuple[float, str]]:
    """{source name: (value, HPA column label)} for '<kind> RNA - ...' columns."""
    values = {}
    for label, value in row.items():
        match = re.match(rf"^{kind} RNA - (.+) \[[^\[\]]+\]$", label)
        number = _number(value)
        if match and number is not None:
            values[match.group(1)] = (number, label)
    return values


# Gene, synonyms, Ensembl id: what find_gene_row recognises a gene by.
_GENE_ID_COLUMNS = ("g", "gs", "eg")


def _genes_mentioning(api: "HPASearchApiTool", word: str) -> List[str]:
    """Symbols of the genes whose HPA record mentions `word`, in HPA's order."""
    rows = api._make_api_request(word, ",".join(_GENE_ID_COLUMNS))
    if not isinstance(rows, list):
        return []
    return [str(row["Gene"]) for row in rows if row.get("Gene")]


def find_gene_row(
    api: "HPASearchApiTool", gene: str, columns: str, suggest: bool = True
) -> Any:
    """The one HPA row for `gene` (symbol, synonym or Ensembl id), or an error.

    A plain search is free text: it returns every gene whose record mentions
    the word, and its first row can be another gene. `gene_name:` matches the
    symbol or a synonym only, but does not know Ensembl ids.

    HPA returns only the columns asked for, so the ones the gene is recognised
    by are added here; `columns` is what the caller wants to read. With
    `suggest`, an unknown name is answered with the genes that mention it.
    """
    wanted_columns = [c for c in columns.split(",") if c not in _GENE_ID_COLUMNS]
    columns = ",".join([*_GENE_ID_COLUMNS, *wanted_columns])
    gene = str(gene).strip()
    wanted = gene.upper()
    is_ensembl = wanted.startswith("ENSG")
    if is_ensembl:
        gene = wanted = without_ensembl_version(wanted)
    query = gene if is_ensembl else f"gene_name:{gene}"
    rows = api._make_api_request(query, columns)
    if isinstance(rows, dict):
        return rows
    key = "Ensembl" if is_ensembl else "Gene"
    for row in rows:
        if str(row.get(key, "")).upper() == wanted:
            return row
    for row in rows:
        synonyms = row.get("Gene synonym") or []
        if isinstance(synonyms, str):
            synonyms = re.split(r"[,;]\s*", synonyms)
        if wanted in {str(name).upper() for name in synonyms}:
            return row
    result = {
        "status": "error",
        "error": f"Human Protein Atlas has no gene with the name or id '{gene}'.",
    }
    candidates = _genes_mentioning(api, gene) if suggest and not is_ensembl else []
    if candidates:
        shown = candidates[:10]
        result["error"] += (
            f" {len(candidates)} gene record(s) mention the word, which does not "
            f"make them the gene meant: {', '.join(shown)}"
            f"{', ...' if len(candidates) > len(shown) else ''}. "
            "Ask again with the symbol of the one you mean."
        )
        result["candidate_genes"] = shown
    return result


def hpa_unit_from_column_label(label: Any, default: str = "") -> str:
    """Read the unit out of an HPA column header.

    'Single Cell Type RNA - Hepatocytes [nCPM]' -> 'nCPM'.  Never hard-code
    the unit: HPA reports single cell data in nCPM and everything else in
    nTPM, and mislabelling silently changes the meaning of the number.
    """
    match = re.search(r"\[([^\[\]]+)\]\s*$", str(label or ""))
    return match.group(1).strip() if match else default


# ---------------------------------------------------------------------------
# expression_level banding -- ToolUniverse's, NOT HPA's
# ---------------------------------------------------------------------------
# HPA's columns publish a bare nTPM/nCPM number and nothing else, so every
# `expression_level` this module emits is our own coarse banding of that
# number. It lands next to keys that ARE genuine HPA provenance (`source_field`
# names an actual HPA column, `expression_unit` comes from its header), where an
# unmarked "Very high" reads as HPA's verdict. So every response carrying
# `expression_level` also carries `expression_level_basis` naming ToolUniverse
# and quoting the exact cut-offs -- same disclosure voice as the `note` written
# when HPA's tissue name differs from the caller's -- and a reader can reproduce
# the banding from `expression_value` or disregard it. Deliberately says nothing
# about HPA's own published classification, which is not established here.
#
# Every banding in this file is defined below, so the disclosed cut-offs cannot
# drift from the code applying them. (`HPA_get_comprehensive_gene_details...`
# is the one tool whose expression_level is genuinely HPA's -- it reads the
# <level> element out of HPA's XML -- and it does not use these.)


class ExpressionBanding(NamedTuple):
    """A coarse expression banding ToolUniverse applies to HPA's raw number.

    `bands` is ordered high-to-low; a value falling under all of them gets
    `floor`, and a non-numeric value (None, 'N/A') gets `unknown`.
    """

    bands: Tuple[Tuple[float, str], ...]
    floor: str
    unknown: str

    def categorize(self, value: Any) -> str:
        try:
            val = float(value)
        except (ValueError, TypeError):
            return self.unknown
        for cutoff, name in self.bands:
            if val > cutoff:
                return name
        return self.floor

    def basis(self, unit: str) -> str:
        """The disclosure string emitted as `expression_level_basis`."""
        cutoffs = ", ".join(f">{cutoff} = {name}" for cutoff, name in self.bands)
        return (
            "expression_level is computed by ToolUniverse from expression_value; "
            "it is not a classification reported by HPA. Cut-offs applied to the "
            f"{unit} value: {cutoffs}, <={self.bands[-1][0]} = {self.floor}. HPA "
            "publishes the number only, so recompute or ignore this banding as "
            "your analysis requires."
        )

    def basis_for(self, level: Any, unit: str) -> Optional[str]:
        """The disclosure for `level`, or None when no band was ever applied.

        Tested by membership rather than against a sentinel, so it is also
        correct for the levels callers write literally without consulting a
        banding at all ('No data', 'Unknown') -- those rows are already honest
        and need no cut-offs.
        """
        banded = {name for _, name in self.bands} | {self.floor}
        return self.basis(unit) if level in banded else None

    def titled(self) -> "ExpressionBanding":
        """The 'Very high' spelling some tools already emit.

        Derived rather than written out, so the cut-offs and the label wording
        stay single-sourced across both casings.
        """
        return ExpressionBanding(
            tuple((cutoff, name.capitalize()) for cutoff, name in self.bands),
            self.floor.capitalize(),
            self.unknown.capitalize(),
        )


HPA_EXPRESSION_BANDING = ExpressionBanding(
    ((50, "very high"), (10, "high"), (1, "medium"), (0.1, "low")),
    floor="very low",
    unknown="unknown",
)
HPA_EXPRESSION_BANDING_TITLE = HPA_EXPRESSION_BANDING.titled()

# HPAGetContextualBiologicalProcessTool bands the same kind of nTPM number, but
# with its own vocabulary and no >50 tier -- and it feeds the result into a
# prose `contextual_conclusion` and a `functional_relevance` verdict, so the
# invented cut-offs travel further there than anywhere else in this file. Kept
# verbatim (changing them would change that tool's answers); disclosed like the
# rest.
HPA_CONTEXTUAL_EXPRESSION_BANDING = ExpressionBanding(
    (
        (10, "highly expressed"),
        (1, "moderately expressed"),
        (0.1, "expressed at low level"),
    ),
    floor="not expressed or very low",
    unknown="expression level unclear",
)


# --- Base Tool Classes ---


@register_tool("HPASearchApiTool")
class HPASearchApiTool(BaseTool):
    """
    Base class for interacting with HPA's search_download.php API.
    Uses HPA's search and download API to get protein expression data.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.timeout = 30
        self.base_url = HPA_SEARCH_API

    def _make_api_request(
        self, search_term: str, columns: str, format_type: str = "json"
    ) -> Dict[str, Any]:
        """Make HPA API request with improved error handling"""
        params = {
            "search": search_term,
            "format": format_type,
            "columns": columns,
            "compress": "no",
        }

        try:
            resp = requests.get(self.base_url, params=params, timeout=self.timeout)
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"No data found for gene '{search_term}'",
                }
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HPA API request failed, HTTP {resp.status_code}",
                    "detail": resp.text,
                }

            if format_type == "json":
                data = resp.json()
                # Ensure we always return a list for consistency
                if not isinstance(data, list):
                    return {
                        "status": "error",
                        "error": "API did not return expected list format",
                    }
                return data
            else:
                return {"tsv_data": resp.text}

        except requests.RequestException as e:
            return {"status": "error", "error": f"HPA API request failed: {str(e)}"}
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Failed to parse HPA response data: {str(e)}",
                "content": resp.text,
            }


@register_tool("HPAJsonApiTool")
class HPAJsonApiTool(BaseTool):
    """
    Base class for interacting with HPA's /{ensembl_id}.json API.
    More efficient for getting comprehensive gene data.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.timeout = 30
        self.base_url_template = HPA_JSON_API_TEMPLATE

    def _make_api_request(self, ensembl_id: str) -> Dict[str, Any]:
        """Make HPA JSON API request for a specific gene"""
        if not re.match(r"^ENS[A-Z]*G\d+(\.\d+)?$", ensembl_id.strip(), re.IGNORECASE):
            # HPA's endpoint 404s identically whether the ID is a
            # validly-formatted-but-unknown Ensembl Gene ID or simply the
            # wrong kind of identifier (e.g. a gene symbol like 'CLEC4C'
            # instead of 'ENSG00000198178'). Catch the format mismatch here so
            # the error tells the caller *why* nothing was found instead of
            # implying the gene itself has no HPA data.
            return {
                "status": "error",
                "error": (
                    f"'{ensembl_id}' is not a valid Ensembl Gene ID format "
                    "(expected e.g. 'ENSG00000141510'). This tool requires an "
                    "Ensembl Gene ID, not a gene symbol -- resolve the symbol "
                    "first (e.g. via Ensembl_lookup_gene_by_symbol)."
                ),
            }
        url = self.base_url_template.format(ensembl_id=ensembl_id)
        try:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"No data found for Ensembl ID '{ensembl_id}'",
                }
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HPA JSON API request failed, HTTP {resp.status_code}",
                    "detail": resp.text,
                }

            return resp.json()

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": f"HPA JSON API request failed: {str(e)}",
            }
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Failed to parse HPA JSON response: {str(e)}",
                "content": resp.text,
            }


@register_tool("HPAXmlApiTool")
class HPAXmlApiTool(BaseTool):
    """
    Base class for interacting with HPA's /{ensembl_id}.xml API.
    Optimized for comprehensive XML data extraction.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.timeout = 45
        self.base_url_template = HPA_XML_API_TEMPLATE

    def _make_api_request(self, ensembl_id: str) -> ET.Element:
        """Make HPA XML API request for a specific gene"""
        url = self.base_url_template.format(ensembl_id=ensembl_id)
        try:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 404:
                raise Exception(f"No XML data found for Ensembl ID '{ensembl_id}'")
            if resp.status_code != 200:
                raise Exception(f"HPA XML API request failed, HTTP {resp.status_code}")

            return ET.fromstring(resp.content)
        except requests.RequestException as e:
            raise Exception(f"HPA XML API request failed: {str(e)}")
        except ET.ParseError as e:
            raise Exception(f"Failed to parse HPA XML response: {str(e)}")


@register_tool("HPASearchTool")
class HPASearchTool(HPASearchApiTool):
    """
    Generic search tool for Human Protein Atlas.

    This tool allows custom search queries and retrieval of specific columns from the
    Human Protein Atlas API. It provides more flexibility than the specialized tools
    by allowing direct access to the search API with custom parameters.

    Args:
        search_query (str): The search term to query for (e.g., gene name, description).
        columns (str, optional): Comma-separated list of columns to retrieve.
            Defaults to "g,gs,gd" (Gene, Gene synonym, Gene description).

            Available columns and their specifiers:
            - g: Gene name
            - gs: Gene synonym
            - gd: Gene description
            - eg: Ensembl ID
            - up: UniProt ID
            - upbp: Biological process
            - pe: Protein existence
            - scl: Subcellular location
            - scml: Subcellular main location
            - scal: Subcellular additional location
            - rnats: RNA tissue specificity
            - rnatsm: RNA tissue specific nTPM (null unless enriched in a tissue)
            - rnabcsm: RNA blood cell specific nTPM
            - rnabrsm: RNA brain regional specific nTPM
            - rnascsm: RNA single cell type specific nCPM
            - t_RNA_<tissue>: RNA level in one tissue, e.g. t_RNA_liver

            HPA drops a code it does not know without an error.

        format (str, optional): Response format, "json" or "tsv". Defaults to "json".

    Returns:
        dict: A dictionary containing the search results.
            If successful, returns the API response (list of entries).
            If failed, returns a dictionary with an "error" key.

    Example:
        >>> tool = HPASearchTool()
        >>> result = tool.run({
        ...     "search_query": "p53",
        ...     "columns": "g,gs,scml,rnats",
        ...     "format": "json"
        ... })
        >>> print(result[0]["Gene"])
        TP53
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute the search tool.

        Args:
            arguments (Dict[str, Any]): Dictionary containing:
                - search_query (str): The term to search for.
                - columns (str, optional): Columns to retrieve.
                - format (str, optional): Response format.

        Returns:
            Dict[str, Any]: Search results or error message.
        """
        search_query = arguments.get("search_query")
        columns = arguments.get("columns", "g,gs,gd")
        format_type = arguments.get("format", "json")

        if not search_query:
            return {"status": "error", "error": "Parameter 'search_query' is required"}

        codes = []
        renamed = []
        for code in str(columns or "g,gs,gd").split(","):
            code = code.strip()
            real = HPA_RETIRED_COLUMN_CODES.get(code, code)
            if real != code:
                renamed.append(f"'{code}' was sent as '{real}'")
            if real and real not in codes:
                codes.append(real)

        result = self._make_api_request(search_query, ",".join(codes), format_type)
        if isinstance(result, dict) and result.get("status") == "error":
            return result
        notes = renamed
        if isinstance(result, list):
            returned = len(result[0]) if result else len(codes)
        else:
            header = (result.get("tsv_data") or "").split("\n", 1)[0]
            returned = len(header.split("\t"))
        if returned < len(codes):
            notes = notes + [
                f"HPA returned {returned} columns for {len(codes)} codes; it drops "
                "a code it does not know without an error"
            ]
        answer = {"status": "success", "data": result}
        if notes:
            answer["note"] = "; ".join(notes) + "."
        return answer


# --- New Enhanced Tools Based on Your Optimization Plan ---


@register_tool("HPAGetRnaExpressionBySourceTool")
class HPAGetRnaExpressionBySourceTool(HPASearchApiTool):
    """
    Get RNA expression for a gene from specific biological sources using optimized columns parameter.
    This tool directly leverages the comprehensive columns table for efficient queries.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # Aggregate "*specific nTPM" enrichment-summary columns, kept only as a
        # last-resort fallback. NOTE: of these four codes only `rnatsm` is a
        # real HPA column -- `rnablm`/`rnabrm`/`rnascm` are silently dropped
        # (the real codes are `rnabcsm`/`rnabrsm`/`rnascsm`). They are left
        # verbatim for backwards compatibility; the per-source columns below
        # are what actually answer a query, and they carry a value for every
        # gene rather than only the ones HPA classifies as enriched.
        self.source_column_mappings = {
            "tissue": "rnatsm",  # RNA tissue specific nTPM
            "blood": "rnablm",  # RNA blood lineage specific nTPM
            "brain": "rnabrm",  # RNA brain region specific nTPM
            "single_cell": "rnascm",  # RNA single cell type specific nTPM
        }

        # Fix-R4A-2 / Fix-R31: HPA silently drops unknown column codes, so a
        # bad code is indistinguishable from "no data" and the tool ended up
        # blaming the caller's source name. Prefixes and the per-source-name
        # column catalogue now come from HPA's published `data-abbr` list (see
        # the module header), so `single_cell` and `blood` return real numbers
        # instead of a permanent N/A.
        self.source_column_prefixes = {
            key: spec["prefix"] for key, spec in HPA_SOURCE_COLUMNS.items()
        }

        # HPA's unit differs per source family: single cell is nCPM, the rest
        # are nTPM. Never hard-code one unit for all of them.
        self.source_units = {
            key: spec["unit"] for key, spec in HPA_SOURCE_COLUMNS.items()
        }

        self.api_response_fields = {
            "tissue": "RNA tissue specific nTPM",
            "blood": "RNA blood lineage specific nTPM",
            "brain": "RNA brain region specific nTPM",
            "single_cell": "RNA single cell type specific nTPM",
        }

        # source_name -> the exact HPA column suffixes it resolves to. Values
        # are real column codes, not free-text guesses.
        self.source_name_mappings = {
            key: spec["aliases"] for key, spec in HPA_SOURCE_COLUMNS.items()
        }

        # The canonical HPA names behind those aliases, for error messages.
        self.source_canonical_names = {
            key: sorted(spec["canonical"], key=str.lower)
            for key, spec in HPA_SOURCE_COLUMNS.items()
        }

        # source_name -> why HPA cannot answer it at all (it has no RNA column).
        self.unavailable_sources = HPA_UNAVAILABLE_SOURCES

    @staticmethod
    def _categorize_expression(expression_value):
        """Bucket an nTPM/nCPM value into a coarse expression level."""
        return HPA_EXPRESSION_BANDING.categorize(expression_value)

    def _query_source_column(self, gene_name, source_type, candidate_names):
        """Fetch a source's value from its dedicated HPA column.

        `candidate_names` are exact HPA column suffixes, most-representative
        first; they are requested in a single call (HPA drops the ones it does
        not know without failing the request) and the first candidate that
        carries a value wins.

        Returns (value, column_label) or (None, None) when HPA has no such
        column or no value for this gene.
        """
        prefix = self.source_column_prefixes.get(source_type)
        if not prefix:
            return None, None

        columns = []
        for candidate in candidate_names:
            if not candidate:
                continue
            column = prefix + str(candidate).strip().replace(" ", "_")
            if column not in columns:
                columns.append(column)
        if not columns:
            return None, None

        # find_gene_row restricts the search to the symbol, its synonyms and
        # Ensembl ids, and refuses to answer with another gene. Reading the
        # first row of a free-text search instead gave 'insulin' the insulin
        # RECEPTOR's 60.3 nTPM in pancreas (INS itself has 12,197.1) and 'TP5'
        # ATP5F1A's 412.8 in liver, both reported under the name asked for.
        try:
            row = find_gene_row(self, gene_name, ",".join(columns), suggest=False)
        except Exception:
            return None, None
        if not isinstance(row, dict) or "error" in row:
            return None, None

        # HPA labels the columns e.g. "Brain RNA - thalamus [nTPM]" or
        # "Single Cell Type RNA - Hepatocytes [nCPM]"; match the part after
        # " RNA - " back to the requested suffix.
        by_slug = {}
        for key, value in row.items():
            if " RNA - " not in key:
                continue
            source_label = key.split(" RNA - ", 1)[1]
            source_label = re.sub(r"\s*\[[^\[\]]*\]\s*$", "", source_label)
            by_slug.setdefault(hpa_slug(source_label), (value, key))

        for candidate in candidate_names:
            hit = by_slug.get(hpa_slug(candidate))
            if hit and hit[0] not in (None, "", "N/A"):
                return hit

        # Lenient fallback: HPA returned a per-source column we could not tie
        # back to a candidate name (renamed column). Use it rather than
        # reporting "no data" for a value HPA clearly published.
        for value, key in by_slug.values():
            if value not in (None, "", "N/A"):
                return value, key
        return None, None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        source_type = arguments.get("source_type", "").lower()
        source_name = (
            arguments.get("source_name", "").lower().replace(" ", "_").replace("-", "_")
        )

        if not gene_name:
            return error_payload("Parameter 'gene_name' is required")
        if not source_type:
            return error_payload("Parameter 'source_type' is required")
        if not source_name:
            return error_payload("Parameter 'source_name' is required")

        # Validate source type
        if source_type not in self.source_column_mappings:
            available_types = ", ".join(self.source_column_mappings.keys())
            return error_payload(
                f"Invalid source_type '{source_type}'. Available types: {available_types}"
            )

        # Names HPA does not publish an RNA column for at all: say so
        # explicitly instead of returning a permanent, unexplained "N/A".
        unavailable = self.unavailable_sources.get(source_type, {})
        if source_name in unavailable:
            return error_payload(
                f"HPA has no RNA expression column for source_name "
                f"'{source_name}' (source_type '{source_type}'). "
                + unavailable[source_name]
            )

        # Enhanced validation with intelligent recommendations
        if source_name not in self.source_name_mappings[source_type]:
            available_sources = sorted(self.source_name_mappings[source_type].keys())

            # Find similar source names (fuzzy matching)
            similar_sources = []
            source_keywords = source_name.replace("_", " ").split()

            for valid_source in available_sources:
                # Direct substring matching
                if (
                    source_name.lower() in valid_source.lower()
                    or valid_source.lower() in source_name.lower()
                ):
                    similar_sources.append(valid_source)
                    continue

                # Check with underscores removed/normalized
                normalized_input = source_name.lower().replace("_", "").replace(" ", "")
                normalized_valid = (
                    valid_source.lower().replace("_", "").replace(" ", "")
                )
                if (
                    normalized_input in normalized_valid
                    or normalized_valid in normalized_input
                ):
                    similar_sources.append(valid_source)
                    continue

                # Check individual keywords
                for keyword in source_keywords:
                    if (
                        keyword.lower() in valid_source.lower()
                        or valid_source.lower() in keyword.lower()
                    ):
                        similar_sources.append(valid_source)
                        break

            error_msg = (
                f"Invalid source_name '{source_name}' for source_type '{source_type}'. "
            )
            if similar_sources:
                error_msg += f"Similar options: {similar_sources[:3]}. "
            # HPA publishes ~160 single cell types; listing every alias makes
            # the message unusable, so show the canonical names and cap them.
            canonical = self.source_canonical_names[source_type]
            shown = canonical[:40]
            error_msg += (
                f"Valid HPA names for '{source_type}' ({len(canonical)} total): {shown}"
            )
            if len(canonical) > len(shown):
                error_msg += f" ... and {len(canonical) - len(shown)} more"
            return error_payload(error_msg)

        try:
            # Prefer HPA's dedicated per-source column -- it carries a value
            # for every gene, not just the ones enriched in this source type.
            candidates = list(self.source_name_mappings[source_type][source_name])
            candidates.append(source_name.replace("_", " "))
            direct_value, direct_label = self._query_source_column(
                gene_name, source_type, candidates
            )
            if direct_value is not None:
                # Unit comes from HPA's own column header, never a hard-coded
                # default: sc_RNA_* columns are [nCPM].
                unit = hpa_unit_from_column_label(
                    direct_label, self.source_units.get(source_type, "nTPM")
                )
                direct_level = self._categorize_expression(direct_value)
                data = {
                    "gene_name": gene_name,
                    "source_type": source_type,
                    "source_name": source_name,
                    "expression_value": direct_value,
                    "expression_level": direct_level,
                    "expression_unit": unit,
                    "column_queried": direct_label,
                    "status": "ok",
                }
                # Every other key here is genuine HPA provenance; mark the one
                # that is not.
                basis = HPA_EXPRESSION_BANDING.basis_for(direct_level, unit)
                if basis:
                    data["expression_level_basis"] = basis
                # If the request resolved to a differently-named HPA column
                # (an alias, or a subset standing in for an aggregate HPA does
                # not publish), say which column the number actually is.
                matched_label = direct_label.split(" RNA - ", 1)[-1]
                matched_label = re.sub(r"\s*\[[^\[\]]*\]\s*$", "", matched_label)
                if hpa_slug(matched_label) != hpa_slug(source_name):
                    others = [
                        c
                        for c in self.source_name_mappings[source_type][source_name]
                        if hpa_slug(c) != hpa_slug(matched_label)
                    ]
                    note = (
                        f"HPA has no column named '{source_name}' for source_type "
                        f"'{source_type}'; this value is from its '{matched_label}' "
                        "column."
                    )
                    if others:
                        note += f" Other columns this name covers: {others}."
                    data["note"] = note
                return {"status": "success", "data": data}

            # Get the correct API column
            api_column = self.source_column_mappings[source_type]

            # A gene HPA does not hold used to be a SUCCESS carrying
            # expression_value 'N/A' and an inner status 'Gene not found',
            # which reads as "no expression" for a name that was never
            # recognised. It is a failed lookup, so it is an error -- and it
            # has to stay distinct from a known gene with no value for this
            # source, which is reported below with its own note.
            gene_data = find_gene_row(self, gene_name, api_column)
            if "error" in gene_data:
                return gene_data

            # Extract expression data from the API response
            expression_value = "N/A"
            available_sources = []

            # Get the expression data dictionary for this source type
            api_field_name = self.api_response_fields[source_type]
            expression_data = gene_data.get(api_field_name)

            if expression_data and isinstance(expression_data, dict):
                available_sources = list(expression_data.keys())

                # Get possible names for this source
                possible_names = self.source_name_mappings[source_type][source_name]

                # Try to find a matching source name in the response
                for source_key in expression_data.keys():
                    source_key_lower = source_key.lower()
                    for possible_name in possible_names:
                        if (
                            possible_name.lower() in source_key_lower
                            or source_key_lower in possible_name.lower()
                        ):
                            expression_value = expression_data[source_key]
                            break
                    if expression_value != "N/A":
                        break

                # If exact match not found, look for partial matches
                if expression_value == "N/A":
                    source_keywords = source_name.replace("_", " ").split()
                    for source_key in expression_data.keys():
                        source_key_lower = source_key.lower()
                        for keyword in source_keywords:
                            if keyword in source_key_lower:
                                expression_value = expression_data[source_key]
                                break
                        if expression_value != "N/A":
                            break

            expression_level = self._categorize_expression(expression_value)
            # Per-source-family unit, not a blanket "nTPM": HPA's single cell
            # columns are nCPM.
            unit = self.source_units.get(source_type, "nTPM")

            result = {
                "gene_name": gene_data.get("Gene", gene_name),
                "gene_synonym": gene_data.get("Gene synonym", ""),
                "source_type": source_type,
                "source_name": source_name,
                "expression_value": expression_value,
                "expression_level": expression_level,
                "expression_unit": unit,
                "column_queried": api_column,
                # Do not hide valid HPA sources in the aggregate-column
                # fallback.  The old [:10] slice made the tail unreachable.
                "available_sources": available_sources,
                "total_available_sources": len(available_sources),
                "status": (
                    "success"
                    if expression_value != "N/A"
                    else "no_expression_data_for_source"
                ),
            }
            basis = HPA_EXPRESSION_BANDING.basis_for(expression_level, unit)
            if basis:
                result["expression_level_basis"] = basis
            if expression_value == "N/A":
                result["note"] = (
                    f"HPA's per-source column for '{source_name}' returned no value "
                    f"and the '{api_column}' enrichment-summary fallback carried "
                    "nothing either. 'N/A' here means HPA published no number for "
                    "this gene/source pair, not that the source name is invalid."
                )
            return {"status": "success", "data": result}

        except Exception as e:
            return error_payload(
                f"Failed to retrieve RNA expression data: {str(e)}",
                gene_name=gene_name,
                source_type=source_type,
                source_name=source_name,
            )


@register_tool("HPAGetSubcellularLocationTool")
class HPAGetSubcellularLocationTool(HPASearchApiTool):
    """
    Get annotated subcellular locations for a protein using optimized columns parameter.
    Uses scml (main location) and scal (additional location) columns for efficient queries.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}

        # Use specific columns for subcellular location data. Through
        # find_gene_row, so the answer is this gene's and not the first hit of
        # a free-text search: 'insulin' used to return INSR's locations and
        # 'TP5' ATP5F1A's, each under the name that was asked for.
        gene_data = find_gene_row(self, gene_name, "scml,scal")

        if "error" in gene_data:
            return gene_data

        # Parse main and additional locations
        main_location = gene_data.get("Subcellular main location", "")
        additional_location = gene_data.get("Subcellular additional location", "")

        # Handle different data types (string or list)
        if isinstance(main_location, list):
            main_locations = main_location
        elif isinstance(main_location, str):
            main_locations = (
                [loc.strip() for loc in main_location.split(";") if loc.strip()]
                if main_location
                else []
            )
        else:
            main_locations = []

        if isinstance(additional_location, list):
            additional_locations = additional_location
        elif isinstance(additional_location, str):
            additional_locations = (
                [loc.strip() for loc in additional_location.split(";") if loc.strip()]
                if additional_location
                else []
            )
        else:
            additional_locations = []

        return {
            "status": "success",
            "data": {
                "gene_name": gene_data.get("Gene", gene_name),
                "gene_synonym": gene_data.get("Gene synonym", ""),
                "main_locations": main_locations,
                "additional_locations": additional_locations,
                "total_locations": len(main_locations) + len(additional_locations),
                "location_summary": self._generate_location_summary(
                    main_locations, additional_locations
                ),
            },
        }

    def _generate_location_summary(
        self, main_locs: List[str], add_locs: List[str]
    ) -> str:
        """Generate a summary of subcellular locations"""
        if not main_locs and not add_locs:
            return "No subcellular location data available"

        summary_parts = []
        if main_locs:
            summary_parts.append(f"Primary: {', '.join(main_locs)}")
        if add_locs:
            summary_parts.append(f"Additional: {', '.join(add_locs)}")

        return "; ".join(summary_parts)


# --- Existing Tools (Updated with improvements) ---


@register_tool("HPASearchGenesTool")
class HPASearchGenesTool(HPASearchApiTool):
    """
    Search for matching genes by gene name, keywords, or cell line names and return Ensembl ID list.
    This is the entry tool for many query workflows.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        search_query = arguments.get("search_query")
        if not search_query:
            return {"status": "error", "error": "Parameter 'search_query' is required"}

        # 'g' for Gene name, 'gs' for Gene synonym, 'eg' for Ensembl ID
        columns = "g,gs,eg"
        result = self._make_api_request(search_query, columns)

        if "error" in result:
            return result

        if not result or not isinstance(result, list):
            return {
                "status": "error",
                "error": f"No matching genes found for query '{search_query}'",
            }

        formatted_results = []
        for gene in result:
            gene_synonym = gene.get("Gene synonym", "")
            if isinstance(gene_synonym, str):
                synonyms = gene_synonym.split(", ") if gene_synonym else []
            elif isinstance(gene_synonym, list):
                synonyms = gene_synonym
            else:
                synonyms = []

            formatted_results.append(
                {
                    "gene_name": gene.get("Gene"),
                    "ensembl_id": gene.get("Ensembl"),
                    "gene_synonyms": synonyms,
                }
            )

        # Fix-R19D-1: HPA's search_download.php does a broad full-text
        # match with no server-side limit param (confirmed live: a
        # "limit" query param has no effect) -- a short, valid gene
        # symbol like "INS" returned 8,441 genes (1.4MB), many not even
        # containing the query as a substring. Rank exact gene-symbol
        # matches first and cap the response client-side; the caller can
        # raise max_results for a deliberately broad search.
        query_upper = search_query.upper()
        formatted_results.sort(
            key=lambda g: (g.get("gene_name") or "").upper() != query_upper
        )
        total_matches = len(formatted_results)
        max_results = arguments.get("max_results", 50)
        offset = arguments.get("offset", 0)
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or max_results < 1
        ):
            return {
                "status": "error",
                "error": "max_results must be a positive integer",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        truncated_results = formatted_results[offset : offset + max_results]
        has_more = offset + len(truncated_results) < total_matches

        return {
            "status": "success",
            "data": {
                "search_query": search_query,
                "match_count": len(truncated_results),
                "total_matches": total_matches,
                "offset": offset,
                "limit": max_results,
                "has_more": has_more,
                "next_offset": offset + len(truncated_results) if has_more else None,
                "truncated": offset > 0 or has_more,
                "result_set_complete": offset == 0
                and len(truncated_results) == total_matches,
                "genes": truncated_results,
            },
        }


@register_tool("HPAGetComparativeExpressionTool")
class HPAGetComparativeExpressionTool(HPASearchApiTool):
    """
    Compare a gene's RNA level in one cell line with healthy tissues.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        cell_line = str(arguments.get("cell_line") or "").strip()

        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}
        if not _squeezed(cell_line):
            return {"status": "error", "error": "Parameter 'cell_line' is required"}

        tissues = ",".join(f"t_RNA_{t}" for t in HPA_TISSUE_RNA_COLUMNS)
        row = find_gene_row(self, gene_name, f"{tissues},{HPA_ALL_CELL_LINE_COLUMNS}")
        if "error" in row:
            return row

        lines = _rna_values(row, "Cell line")
        if not lines:
            return {
                "status": "error",
                "error": f"Human Protein Atlas has no cell line RNA data for '{gene_name}'.",
            }
        name, options = self._match_cell_line(cell_line, lines)
        if name is None:
            error = f"Human Protein Atlas has no cell line '{cell_line}'. "
            if options:
                error = f"'{cell_line}' does not name one cell line. "
                error += f"Similar names: {options[:15]}. "
            error += f"{len(lines)} cell lines have a value for this gene."
            return {"status": "error", "error": error}

        value, label = lines[name]
        healthy = {t: v for t, (v, _) in _rna_values(row, "Tissue").items()}
        median = statistics.median(healthy.values()) if healthy else None
        data = {
            "gene_name": gene_name,
            "gene_symbol": row.get("Gene", gene_name),
            "gene_synonym": row.get("Gene synonym", ""),
            "cell_line": cell_line.lower(),
            "hpa_cell_line": name,
            "cell_line_expression": f"{value:.10g}",
            "healthy_tissue_expression": "N/A" if median is None else f"{median:.10g}",
            "expression_unit": "nTPM (normalized Transcripts Per Million)",
            "comparison_summary": self._generate_comparison_summary(value, median),
            "source_field": label,
        }
        if healthy:
            low = min(healthy, key=healthy.get)
            high = max(healthy, key=healthy.get)
            data["healthy_tissue_basis"] = (
                f"healthy_tissue_expression is the median, computed by "
                f"ToolUniverse, of HPA's {len(healthy)} consensus tissues; they "
                f"range from {healthy[low]:.10g} ({low}) to {healthy[high]:.10g} ({high})."
            )
        return {"status": "success", "data": data}

    @staticmethod
    def _match_cell_line(
        asked: str, lines: Dict[str, Any]
    ) -> Tuple[Optional[str], List[str]]:
        """(HPA's name, []) for one match, else (None, similar names)."""
        key = _squeezed(asked)
        key = HPA_CELL_LINE_ALIASES.get(key, key)
        by_key = {}
        for name in lines:
            by_key.setdefault(_squeezed(name), []).append(name)
        exact = by_key.get(key, [])
        if len(exact) == 1:
            return exact[0], []
        similar = exact or [n for k, ns in by_key.items() if key in k for n in ns]
        return None, sorted(similar)

    def _generate_comparison_summary(self, cell_val, tissue_val) -> str:
        """Generate expression level comparison summary"""
        if cell_val is None or tissue_val is None:
            return "Insufficient data for comparison"
        if cell_val > tissue_val * 2:
            return f"Expression more than 2-fold higher in cell line ({cell_val:.2f} vs {tissue_val:.2f})"
        if tissue_val > cell_val * 2:
            return f"Expression more than 2-fold higher in healthy tissues ({tissue_val:.2f} vs {cell_val:.2f})"
        return f"Expression levels similar (cell line: {cell_val:.2f}, healthy tissues: {tissue_val:.2f})"


@register_tool("HPAGetDiseaseExpressionTool")
class HPAGetDiseaseExpressionTool(HPASearchApiTool):
    """
    Compare a gene's RNA level in cell lines of a cancer with a healthy tissue.

    HPA's download API has no RNA column for patient tumours, so the disease
    side is the cell lines of that cancer, and every answer says so.
    """

    # disease -> (HPA cell line group, healthy tissue it is compared with)
    cancers = {
        "brain_cancer": ("brain_cancer", "cerebral_cortex"),
        "breast_cancer": ("breast_cancer", "breast"),
        "colon_cancer": ("colorectal_cancer", "colon"),
        "lung_cancer": ("lung_cancer", "lung"),
        "liver_cancer": ("liver_cancer", "liver"),
        "prostate_cancer": ("prostate_cancer", "prostate"),
        "kidney_cancer": ("kidney_cancer", "kidney"),
        "pancreatic_cancer": ("pancreatic_cancer", "pancreas"),
        "stomach_cancer": ("gastric_cancer", "stomach_1"),
        "ovarian_cancer": ("ovarian_cancer", "ovary"),
        "colorectal_cancer": ("colorectal_cancer", "colon"),
        "gastric_cancer": ("gastric_cancer", "stomach_1"),
        "bladder_cancer": ("bladder_cancer", "urinary_bladder"),
        "cervical_cancer": ("cervical_cancer", "cervix"),
        "esophageal_cancer": ("esophageal_cancer", "esophagus"),
        "skin_cancer": ("skin_cancer", "skin_1"),
        "testis_cancer": ("testis_cancer", "testis"),
        "thyroid_cancer": ("thyroid_cancer", "thyroid_gland"),
        "uterine_cancer": ("uterine_cancer", "endometrium_1"),
    }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        tissue_type = str(arguments.get("tissue_type") or "").strip().lower()
        disease_name = str(arguments.get("disease_name") or "").strip().lower()

        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}
        if not disease_name:
            return {"status": "error", "error": "Parameter 'disease_name' is required"}

        asked = hpa_slug(disease_name)
        matches = [asked] if asked in self.cancers else []
        if not matches and asked:
            matches = [k for k in self.cancers if asked in k or k in asked]
        if len(matches) != 1:
            error = f"Unsupported disease_name '{disease_name}'. "
            if matches:
                error += "It fits more than one cancer. "
            names = [k.replace("_", " ") for k in self.cancers]
            return {
                "status": "error",
                "error": f"{error}All supported diseases: {names}",
            }
        group, tissue = self.cancers[matches[0]]
        if tissue_type:
            known = HPA_TISSUE_COLUMN_ALIASES.get(hpa_slug(tissue_type))
            if not known:
                return {
                    "status": "error",
                    "error": (
                        f"Human Protein Atlas has no RNA column for tissue_type "
                        f"'{tissue_type}'. Leave it out to compare with "
                        f"'{tissue}', or use one of: {list(HPA_TISSUE_RNA_COLUMNS)}"
                    ),
                }
            tissue = known[0]

        row = find_gene_row(self, gene_name, f"t_RNA_{tissue},cell_RNA_{group}")
        if "error" in row:
            return row

        lines = {n: v for n, (v, _) in _rna_values(row, "Cell line").items()}
        disease = statistics.median(lines.values()) if lines else None
        healthy = next((v for v, _ in _rna_values(row, "Tissue").values()), None)
        data = {
            "gene_name": gene_name,
            "gene_symbol": row.get("Gene", gene_name),
            "gene_synonym": row.get("Gene synonym", ""),
            "tissue_type": tissue_type or "Not specified",
            "disease_name": disease_name,
            "disease_expression": "N/A" if disease is None else f"{disease:.10g}",
            "healthy_expression": "N/A" if healthy is None else f"{healthy:.10g}",
            "healthy_tissue": tissue,
            "expression_unit": "nTPM (normalized Transcripts Per Million)",
            "disease_vs_healthy": self._compare(disease, healthy, tissue),
        }
        if lines:
            low, high = min(lines, key=lines.get), max(lines, key=lines.get)
            data["cell_lines_measured"] = len(lines)
            data["disease_expression_basis"] = (
                f"Median, computed by ToolUniverse, of HPA's {len(lines)} "
                f"{group.replace('_', ' ')} cell lines ({lines[low]:.10g} in {low} to "
                f"{lines[high]:.10g} in {high}). These are cultured cell lines, not "
                "patient tumours: HPA's download API has no tumour RNA column."
            )
        return {"status": "success", "data": data}

    @staticmethod
    def _compare(disease, healthy, tissue) -> str:
        if disease is None or healthy is None:
            return "Insufficient data for comparison"
        where = f"healthy {tissue.removesuffix('_1').replace('_', ' ')}"
        values = f"(median {disease:.2f} vs {healthy:.2f})"
        if disease > healthy * 2:
            fold = f"{disease / healthy:.2f} fold " if healthy else ""
            return f"Cancer cell lines {fold}higher than {where} {values}"
        if healthy > disease * 2:
            fold = f"{healthy / disease:.2f} fold " if disease else ""
            return f"Cancer cell lines {fold}lower than {where} {values}"
        return f"Cancer cell lines within 2 fold of {where} {values}"


@register_tool("HPAGetBiologicalProcessTool")
class HPAGetBiologicalProcessTool(HPASearchApiTool):
    """
    Get biological process information related to a gene.
    Get specific biological processes a gene is involved in by gene name.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # Predefined biological process list
        self.target_processes = [
            "Apoptosis",
            "Biological rhythms",
            "Cell cycle",
            "Host-virus interaction",
            "Necrosis",
            "Transcription",
            "Transcription regulation",
        ]

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        filter_processes = arguments.get("filter_processes", True)

        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}

        # Request biological process data for the gene. Through find_gene_row:
        # a free-text search answers 'insulin' with INSR and 'TP5' with
        # ATP5F1A, whose processes then stand in for the gene asked for.
        gene_data = find_gene_row(self, gene_name, "upbp")

        if "error" in gene_data:
            return gene_data

        # Parse biological processes
        biological_processes = gene_data.get("Biological process", "")
        if not biological_processes or biological_processes == "N/A":
            return {
                "status": "success",
                "data": {
                    "gene_name": gene_name,
                    "gene_symbol": gene_data.get("Gene", gene_name),
                    "gene_synonym": gene_data.get("Gene synonym", ""),
                    "biological_processes": [],
                    "target_processes_found": [],
                    "target_process_names": [],
                    "total_processes": 0,
                    "target_processes_count": 0,
                },
            }

        # Split and clean process list - handle both string and list formats
        processes_list = []
        if isinstance(biological_processes, list):
            processes_list = biological_processes
        elif isinstance(biological_processes, str):
            # Usually separated by semicolon or comma
            processes_list = [
                p.strip()
                for p in biological_processes.replace(";", ",").split(",")
                if p.strip()
            ]

        # Filter target processes
        target_found = []
        if filter_processes:
            for process in processes_list:
                for target in self.target_processes:
                    if target.lower() in process.lower():
                        target_found.append(
                            {"target_process": target, "full_description": process}
                        )

        return {
            "status": "success",
            "data": {
                "gene_name": gene_name,
                "gene_symbol": gene_data.get("Gene", gene_name),
                "gene_synonym": gene_data.get("Gene synonym", ""),
                "biological_processes": processes_list,
                "target_processes_found": target_found,
                "target_process_names": [tp["target_process"] for tp in target_found],
                "total_processes": len(processes_list),
                "target_processes_count": len(target_found),
            },
        }


@register_tool("HPAGetCancerPrognosticsTool")
class HPAGetCancerPrognosticsTool(HPAJsonApiTool):
    """
    Get prognostic value of a gene across various cancers.
    Uses the efficient JSON API to retrieve cancer prognostic data.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ensembl_id = without_ensembl_version(arguments.get("ensembl_id"))
        if not ensembl_id:
            return {"status": "error", "error": "Parameter 'ensembl_id' is required"}

        data = self._make_api_request(ensembl_id)
        if "error" in data:
            return data

        # HPA assesses a fixed panel of cancer types per gene and reports a
        # p-value for every one of them, including the ones where expression
        # carries no survival signal. `prognostic_summary` only lists the
        # significant ones, so on its own it cannot distinguish "HPA tested this
        # cancer and found nothing" (a citable negative result) from "HPA has no
        # data for this cancer at all". Collect both sets and report the
        # denominator; the non-significant rows go in their own key so callers
        # iterating `prognostic_summary` see exactly what they saw before.
        prognostics = []
        non_prognostics = []
        for key, value in data.items():
            if key.startswith("Cancer prognostics") and isinstance(value, dict):
                if not value:
                    # Empty dict: cancer type not assessed for this gene.
                    continue
                cancer_type = key.replace("Cancer prognostics - ", "").strip()
                if value.get("is_prognostic"):
                    prognostics.append(
                        {
                            "cancer_type": cancer_type,
                            "prognostic_type": value.get("prognostic type", "Unknown"),
                            "p_value": value.get("p_val", "N/A"),
                            "is_prognostic": value.get("is_prognostic", False),
                        }
                    )
                else:
                    non_prognostics.append(
                        {
                            "cancer_type": cancer_type,
                            "prognostic_type": value.get("prognostic type", "") or None,
                            "p_value": value.get("p_val", "N/A"),
                            "is_prognostic": False,
                        }
                    )

        cancers_assessed_count = len(prognostics) + len(non_prognostics)

        return {
            "status": "success",
            "data": {
                "ensembl_id": ensembl_id,
                "gene": data.get("Gene", "Unknown"),
                "gene_synonym": data.get("Gene synonym", ""),
                "cancers_assessed_count": cancers_assessed_count,
                "prognostic_cancers_count": len(prognostics),
                "non_prognostic_cancers_count": len(non_prognostics),
                "prognostic_summary": (
                    prognostics
                    if prognostics
                    else "No significant prognostic value found in the analyzed cancers."
                ),
                "non_prognostic_summary": non_prognostics,
                "note": (
                    "Prognostic value indicates whether high/low expression of this gene "
                    "correlates with patient survival in specific cancer types. "
                    f"HPA assessed {cancers_assessed_count} cancer type(s) for this gene: "
                    f"{len(prognostics)} were significant and are listed in "
                    f"'prognostic_summary'; the remaining {len(non_prognostics)} were "
                    "assessed and found NOT prognostic and are listed with their p-values "
                    "in 'non_prognostic_summary'. A cancer type absent from BOTH lists was "
                    "not assessed by HPA for this gene."
                ),
            },
        }


@register_tool("HPAGetProteinInteractionsTool")
class HPAGetProteinInteractionsTool(HPASearchApiTool):
    """
    Get protein-protein interaction partners for a gene.
    Uses search API to retrieve interaction data.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}

        # Feature-68B-002: HPA 'ppi' column has been deprecated and returns no data.
        # Direct users to EBIProteinsInteractionsTool or STRING tools instead.
        return {
            "status": "error",
            "error": (
                "HPA protein-protein interaction data (ppi column) is no longer available "
                "via the HPA search API. Use EBIProteins_get_interactions with a UniProt "
                "accession, or STRING_get_protein_interactions with a gene symbol "
                "in 'protein_ids' instead."
            ),
        }


@register_tool("HPAGetRnaExpressionByTissueTool")
class HPAGetRnaExpressionByTissueTool(HPAJsonApiTool):
    """
    Query RNA expression levels for a gene in specific tissues.
    More precise than general tissue expression queries.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ensembl_id = without_ensembl_version(arguments.get("ensembl_id"))
        tissue_names = arguments.get("tissue_names", [])

        if not ensembl_id:
            return {"status": "error", "error": "Parameter 'ensembl_id' is required"}
        if not tissue_names or not isinstance(tissue_names, list):
            # Provide helpful tissue name examples
            example_tissues = [
                "brain",
                "liver",
                "heart",
                "kidney",
                "lung",
                "pancreas",
                "skin",
                "muscle",
            ]
            return {
                "status": "error",
                "error": f"Parameter 'tissue_names' is required and must be a list. Example: {example_tissues}",
            }

        data = self._make_api_request(ensembl_id)
        if "error" in data:
            return data

        # "RNA tissue specific nTPM" is HPA's tissue-*enrichment* summary: it is
        # populated only with the handful of tissues a gene is classified as
        # enriched in, not the full ~50-tissue nTPM panel. Reading it alone made
        # every non-enriched tissue look like missing data -- MAPT/'cerebral
        # cortex' returned "No data" while HPA holds 147.9 nTPM for it. Query the
        # per-tissue `t_RNA_<tissue>` columns instead (the same correction
        # already applied to HPAGetRnaExpressionBySourceTool in Fix-R4A-2) and
        # keep the enrichment summary only as a fallback.
        rna_data = data.get("RNA tissue specific nTPM", {})
        if not isinstance(rna_data, dict):
            rna_data = {}
        available_tissues = list(rna_data.keys())

        panel = self._fetch_tissue_panel(ensembl_id, tissue_names)

        expression_results = {}
        for tissue in tissue_names:
            hit = panel.get(tissue)
            if hit is not None:
                value, label = hit
                # HPA's own column header is the source of truth for both the
                # matched tissue and the unit -- never synthesise it from the
                # caller's string, which is how 'skin' used to be reported as
                # "Tissue RNA - skin [nTPM]", a column HPA does not have.
                matched = label.split(" RNA - ", 1)[-1]
                matched = re.sub(r"\s*\[[^\[\]]*\]\s*$", "", matched)
                entry = {
                    "matched_tissue": matched,
                    "expression_value": value,
                    "expression_level": self._categorize_expression(value),
                    "expression_unit": hpa_unit_from_column_label(label, "nTPM"),
                    "source_field": label,
                }
                if hpa_slug(matched) != hpa_slug(tissue):
                    column = HPA_TISSUE_COLUMN_ALIASES.get(
                        hpa_slug(tissue), [hpa_slug(matched)]
                    )[0]
                    entry["note"] = (
                        f"HPA publishes this tissue as '{matched}', not "
                        f"'{tissue}'; the value is from its 't_RNA_{column}' column."
                    )
                expression_results[tissue] = entry
                continue

            unavailable = HPA_UNAVAILABLE_SOURCES["tissue"].get(hpa_slug(tissue))
            if unavailable:
                expression_results[tissue] = {
                    "matched_tissue": "Not found",
                    "expression_value": "N/A",
                    "expression_level": "No data",
                    "note": unavailable,
                }
                continue

            # Fall back to the enrichment summary (case-insensitive substring
            # match), which is all HPA's JSON record carries.
            found_tissue = None
            for available_tissue in available_tissues:
                if (
                    tissue.lower() in available_tissue.lower()
                    or available_tissue.lower() in tissue.lower()
                ):
                    found_tissue = available_tissue
                    break

            if found_tissue:
                expression_results[tissue] = {
                    "matched_tissue": found_tissue,
                    "expression_value": rna_data[found_tissue],
                    "expression_level": self._categorize_expression(
                        rna_data[found_tissue]
                    ),
                    "source_field": "RNA tissue specific nTPM (enrichment summary)",
                }
            else:
                # HPA silently drops unknown columns, so an absent column means
                # the tissue name is not one HPA publishes -- report that as a
                # naming problem rather than as "this gene is not expressed".
                expression_results[tissue] = {
                    "matched_tissue": "Not found",
                    "expression_value": "N/A",
                    "expression_level": "No data",
                    "note": (
                        f"'{tissue}' did not match an HPA tissue column "
                        f"(t_RNA_{self._tissue_column_suffix(tissue)}). This means the "
                        "tissue name is unrecognized, not that the gene lacks "
                        "expression. HPA's consensus tissues: "
                        f"{sorted(HPA_TISSUE_RNA_COLUMNS)}."
                    ),
                }

        result = {
            "ensembl_id": ensembl_id,
            "gene": data.get("Gene", "Unknown"),
            "gene_synonym": data.get("Gene synonym", ""),
            "expression_unit": "nTPM (normalized Transcripts Per Million)",
            "queried_tissues": tissue_names,
            "tissue_expression": expression_results,
            "enriched_tissues": available_tissues,
        }
        # Each row surrounds `expression_level` with real HPA provenance
        # (`source_field` is a literal HPA column name), so the band needs
        # marking -- but there is one row per queried tissue, so state the
        # cut-offs once here rather than repeating them on every row. Omitted
        # when no row was banded at all ("No data" rows are already honest).
        basis = next(
            (
                b
                for b in (
                    HPA_EXPRESSION_BANDING_TITLE.basis_for(
                        row.get("expression_level"), "nTPM"
                    )
                    for row in expression_results.values()
                )
                if b
            ),
            None,
        )
        if basis:
            result["expression_level_basis"] = basis

        return {"status": "success", "data": result}

    @staticmethod
    def _tissue_column_suffix(tissue: str) -> str:
        """Convert a human tissue name to HPA's column suffix form."""
        return hpa_slug(tissue)

    @staticmethod
    def _tissue_column_candidates(tissue: str) -> list[str]:
        """Resolve a caller's tissue name to real HPA `t_RNA_` column suffixes.

        Fix-R31: the slugified name is NOT always a column. HPA publishes
        'skin' as `t_RNA_skin_1`, 'stomach' as `t_RNA_stomach_1` and
        'endometrium' as `t_RNA_endometrium_1`; `t_RNA_skin` etc. are silently
        dropped, which the tool then misreported as an unrecognized tissue
        name. Consult the verified catalogue first, and still try the raw slug
        so a column HPA adds later keeps working without a code change.
        """
        slug = hpa_slug(tissue)
        candidates = list(HPA_TISSUE_COLUMN_ALIASES.get(slug, []))
        if slug and slug not in candidates:
            candidates.append(slug)
        return candidates

    def _fetch_tissue_panel(
        self, ensembl_id: str, tissue_names: List[str]
    ) -> Dict[str, Any]:
        """Fetch per-tissue nTPM values via HPA's search API `t_RNA_<tissue>` columns.

        HPA drops columns it does not recognize instead of erroring, so a tissue
        missing from the response is an unknown tissue name. Returns a mapping of
        the caller's original tissue strings to (value, HPA column header).
        """
        candidates = {t: self._tissue_column_candidates(t) for t in tissue_names}
        columns = ["g", "eg"]
        for suffixes in candidates.values():
            for suffix in suffixes:
                column = f"t_RNA_{suffix}"
                if column not in columns:
                    columns.append(column)
        params = {
            "search": ensembl_id,
            "format": "json",
            "columns": ",".join(columns),
            "compress": "no",
        }
        try:
            resp = requests.get(HPA_SEARCH_API, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                return {}
            rows = resp.json()
        except (requests.RequestException, ValueError):
            return {}
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return {}

        row = rows[0]
        # HPA labels the returned columns "Tissue RNA - <tissue> [nTPM]".
        by_suffix = {}
        for key, value in row.items():
            match = re.match(r"^Tissue RNA - (.+?) \[[^\[\]]+\]$", key)
            if match:
                by_suffix[hpa_slug(match.group(1))] = (value, key)

        panel = {}
        for tissue, suffixes in candidates.items():
            for suffix in suffixes:
                hit = by_suffix.get(suffix)
                if hit and hit[0] not in (None, ""):
                    panel[tissue] = hit
                    break
        return panel

    def _categorize_expression(self, expr_value) -> str:
        """Categorize expression level."""
        return HPA_EXPRESSION_BANDING_TITLE.categorize(expr_value)


@register_tool("HPAGetContextualBiologicalProcessTool")
class HPAGetContextualBiologicalProcessTool(BaseTool):
    """
    Analyze a gene's biological processes in the context of specific tissue or cell line.
    Enhanced with intelligent context validation and recommendation.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # Define all valid context options
        self.valid_contexts = {
            "tissues": [
                "adipose_tissue",
                "adrenal_gland",
                "appendix",
                "bone_marrow",
                "brain",
                "breast",
                "cerebellum",
                "cerebral_cortex",
                "cervix",
                "colon",
                "duodenum",
                "endometrium",
                "esophagus",
                "gallbladder",
                "heart_muscle",
                "kidney",
                "liver",
                "lung",
                "lymph_node",
                "ovary",
                "pancreas",
                "placenta",
                "prostate",
                "rectum",
                "salivary_gland",
                "skeletal_muscle",
                "skin",
                "small_intestine",
                "spleen",
                "stomach",
                "testis",
                "thymus",
                "thyroid_gland",
                "urinary_bladder",
                "vagina",
            ],
            "cell_lines": [
                "hela",
                "mcf7",
                "a549",
                "hepg2",
                "jurkat",
                "pc3",
                "rh30",
                "siha",
                "u251",
            ],
            "blood_cells": [
                "t_cell",
                "b_cell",
                "nk_cell",
                "monocyte",
                "neutrophil",
                "eosinophil",
            ],
            "brain_regions": [
                "cerebellum",
                "cerebral_cortex",
                "hippocampus",
                "hypothalamus",
                "amygdala",
            ],
        }

    @staticmethod
    def _context_columns(category: str, context: str) -> Tuple[str, List[str]]:
        """(HPA columns to request, slugs of the labels that answer)."""
        if category == "cell_lines":
            return HPA_ALL_CELL_LINE_COLUMNS, [context]
        source = {"blood_cells": "blood", "brain_regions": "brain"}.get(
            category, "tissue"
        )
        catalogue = HPA_SOURCE_COLUMNS[source]
        suffixes = catalogue["aliases"].get(context, [context])
        columns = ",".join(f"{catalogue['prefix']}{suffix}" for suffix in suffixes)
        return columns, [hpa_slug(suffix) for suffix in suffixes]

    @staticmethod
    def _context_value(
        row: Dict[str, Any], category: str, wanted: List[str]
    ) -> Tuple[Optional[float], Optional[str]]:
        """(nTPM, HPA column label); the highest subset where HPA has several."""
        if category == "cell_lines":
            lines = _rna_values(row, "Cell line")
            name, _ = HPAGetComparativeExpressionTool._match_cell_line(wanted[0], lines)
            return lines[name] if name else (None, None)
        kind = {"blood_cells": "Blood", "brain_regions": "Brain"}.get(
            category, "Tissue"
        )
        hits = [
            hit
            for name, hit in _rna_values(row, kind).items()
            if hpa_slug(name) in wanted
        ]
        return max(hits) if hits else (None, None)

    def _validate_context(self, context_name: str) -> Dict[str, Any]:
        """Validate context_name and provide intelligent recommendations"""
        context_lower = context_name.lower().replace(" ", "_").replace("-", "_")

        # Check all valid contexts
        all_valid = []
        for category, contexts in self.valid_contexts.items():
            all_valid.extend(contexts)
            if context_lower in contexts:
                return {"valid": True, "category": category}
        for line in self.valid_contexts["cell_lines"]:
            if _squeezed(context_name) == line:  # 'MCF-7', 'Hep-G2'
                return {"valid": True, "category": "cell_lines", "context": line}

        # Find similar contexts (fuzzy matching)
        similar_contexts = []
        context_keywords = context_lower.split("_")

        for valid_context in all_valid:
            for keyword in context_keywords:
                if keyword in valid_context.lower() or valid_context.lower() in keyword:
                    similar_contexts.append(valid_context)
                    break

        return {
            "valid": False,
            "input": context_name,
            "similar_suggestions": similar_contexts[:5],  # Top 5 suggestions
            "all_tissues": self.valid_contexts["tissues"][:10],  # First 10 tissues
            "all_cell_lines": self.valid_contexts["cell_lines"],
            "total_available": len(all_valid),
        }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        context_name = arguments.get("context_name")

        if not gene_name:
            return {"status": "error", "error": "Parameter 'gene_name' is required"}
        if not context_name:
            return {"status": "error", "error": "Parameter 'context_name' is required"}

        # Validate context_name and provide recommendations if invalid
        validation = self._validate_context(context_name)
        if not validation["valid"]:
            error_msg = f"Invalid context_name '{validation['input']}'. "
            if validation["similar_suggestions"]:
                error_msg += f"Similar options: {validation['similar_suggestions']}. "
            error_msg += f"Available tissues: {validation['all_tissues']}... "
            error_msg += f"Available cell lines: {validation['all_cell_lines']}. "
            error_msg += f"Total {validation['total_available']} contexts available."
            return {"status": "error", "error": error_msg}

        try:
            # Step 1: one request for the gene, its processes and the RNA
            # columns of the context
            category = validation["category"]
            context_key = hpa_slug(validation.get("context", context_name))
            columns, wanted = self._context_columns(category, context_key)
            gene_data = find_gene_row(
                HPASearchApiTool({}), gene_name, f"upbp,{columns}"
            )
            if "error" in gene_data:
                return gene_data
            ensembl_id = gene_data.get("Ensembl", "")

            # Step 2: Get biological processes
            biological_processes = gene_data.get("Biological process", "")
            processes_list = []
            if biological_processes and biological_processes != "N/A":
                if isinstance(biological_processes, list):
                    processes_list = biological_processes
                elif isinstance(biological_processes, str):
                    processes_list = [
                        p.strip()
                        for p in biological_processes.replace(";", ",").split(",")
                        if p.strip()
                    ]

            # Step 2: the RNA level in the context. "RNA tissue specific nTPM"
            # is not read: HPA fills it only for genes enriched in a tissue, so
            # it is null for TP53 although liver has 15.6 nTPM.
            context_type = category.replace("_", " ").rstrip("s")
            value, source_field = self._context_value(gene_data, category, wanted)
            expression_value = "N/A" if value is None else f"{value:.10g}"
            expression_level = HPA_CONTEXTUAL_EXPRESSION_BANDING.categorize(value)

            conclusion = (
                f"Gene {gene_name} is involved in {len(processes_list)} "
                f"biological processes. "
            )
            if value is None:
                relevance = "cannot be judged: HPA has no RNA value for this context"
                conclusion += (
                    f"HPA has no RNA value for it in {context_name}, which does "
                    f"not mean that it is absent there."
                )
            else:
                relevance = (
                    "may be functionally relevant"
                    if "not" not in expression_level
                    else "is likely not functionally relevant"
                )
                conclusion += (
                    f"It is {expression_level} in {context_name} "
                    f"({expression_value} nTPM), suggesting its functional roles "
                    f"{relevance} in this {context_type} context."
                )

            result = {
                "gene": gene_data.get("Gene", gene_name),
                "gene_synonym": gene_data.get("Gene synonym", ""),
                "ensembl_id": ensembl_id,
                "context": context_name,
                "context_type": context_type,
                "context_category": validation["category"],
                "expression_in_context": f"{expression_value} nTPM",
                "expression_level": expression_level,
                "total_biological_processes": len(processes_list),
                "returned_biological_processes": len(processes_list),
                "biological_processes": processes_list,
                "contextual_conclusion": conclusion,
                "functional_relevance": relevance,
            }
            if source_field:
                result["source_field"] = source_field
            # `expression_in_context` and `biological_processes` are HPA's;
            # `expression_level` is ours, and here it also drives
            # `functional_relevance` and the `contextual_conclusion` sentence,
            # so the cut-offs behind that verdict have to travel with it.
            basis = HPA_CONTEXTUAL_EXPRESSION_BANDING.basis_for(
                expression_level, "nTPM"
            )
            if basis:
                result["expression_level_basis"] = basis
            return {"status": "success", "data": result}

        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to perform contextual analysis: {str(e)}",
            }


# --- Keep existing comprehensive gene details tool for images ---


@register_tool("HPAGetGenePageDetailsTool")
class HPAGetGenePageDetailsTool(HPAXmlApiTool):
    """
    Get detailed information about a gene page, including images, protein expression, antibody data, etc.
    Get the most comprehensive data by parsing HPA's single gene XML endpoint.
    Enhanced version with improved image extraction and comprehensive data parsing based on optimization plan.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ensembl_id = without_ensembl_version(arguments.get("ensembl_id"))
        include_images = arguments.get("include_images", True)
        include_antibodies = arguments.get("include_antibodies", True)
        include_expression = arguments.get("include_expression", True)

        if not ensembl_id:
            return {"status": "error", "error": "Parameter 'ensembl_id' is required"}

        try:
            root = self._make_api_request(ensembl_id)
            parsed = self._parse_gene_xml(
                root, ensembl_id, include_images, include_antibodies, include_expression
            )
            return {"status": "success", "data": parsed}

        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _parse_gene_xml(
        self,
        root: ET.Element,
        ensembl_id: str,
        include_images: bool,
        include_antibodies: bool,
        include_expression: bool,
    ) -> Dict[str, Any]:
        """Parse gene XML data comprehensively based on actual HPA XML schema"""
        result = {
            "ensembl_id": ensembl_id,
            "gene_name": "",
            "gene_description": "",
            "chromosome_location": "",
            "uniprot_ids": [],
            "summary": {},
        }

        # Extract basic gene information from entry element
        entry_elem = root.find(".//entry")
        if entry_elem is not None:
            # Gene name
            name_elem = entry_elem.find("name")
            if name_elem is not None:
                result["gene_name"] = name_elem.text or ""

            # Gene synonyms
            synonyms = []
            for synonym_elem in entry_elem.findall("synonym"):
                if synonym_elem.text:
                    synonyms.append(synonym_elem.text)
            result["gene_synonyms"] = synonyms

            # Extract Uniprot IDs from identifier/xref elements
            identifier_elem = entry_elem.find("identifier")
            if identifier_elem is not None:
                for xref in identifier_elem.findall("xref"):
                    if xref.get("db") == "Uniprot/SWISSPROT":
                        result["uniprot_ids"].append(xref.get("id", ""))

            # Extract protein classes
            protein_classes = []
            protein_classes_elem = entry_elem.find("proteinClasses")
            if protein_classes_elem is not None:
                for pc in protein_classes_elem.findall("proteinClass"):
                    class_name = pc.get("name", "")
                    if class_name:
                        protein_classes.append(class_name)
            result["protein_classes"] = protein_classes

        # Extract image information with enhanced parsing
        if include_images:
            result["ihc_images"] = self._extract_ihc_images(root)
            result["if_images"] = self._extract_if_images(root)

        # Extract antibody information
        if include_antibodies:
            result["antibodies"] = self._extract_antibodies(root)

        # Extract expression information
        if include_expression:
            result["expression_summary"] = self._extract_expression_summary(root)
            result["tissue_expression"] = self._extract_tissue_expression(root)
            result["cell_line_expression"] = self._extract_cell_line_expression(root)

        # Extract summary statistics
        tissue_rows = result.get("tissue_expression", [])
        detected, assayed = self._count_tissues(tissue_rows)
        result["summary"] = {
            "total_antibodies": len(result.get("antibodies", [])),
            "total_ihc_images": len(result.get("ihc_images", [])),
            "total_if_images": len(result.get("if_images", [])),
            # Fix-R31: this used to be len(tissue_expression), i.e. the number
            # of assayed ROWS -- 184 for NCSTN, of which 135 carried no level
            # at all, 9 said "not detected", and the remainder repeated the
            # same tissue once per antibody ("Skin 1" appeared 4x). HPA
            # publishes ~44 consensus tissues, so the old number was
            # impossible on its face. Count distinct tissues whose IHC level
            # is actually detected.
            "tissues_with_expression": detected,
            "distinct_tissues_assayed": assayed,
            "tissue_expression_rows": len(tissue_rows),
            "cell_lines_with_expression": len(result.get("cell_line_expression", [])),
        }
        result["summary"]["summary_note"] = (
            "'tissues_with_expression' counts distinct tissues with a detected "
            "IHC expression level; rows with no level and rows scored "
            "'not detected' are excluded. 'tissue_expression_rows' is the raw "
            "row count of the tissue_expression array (one row per "
            "tissue x antibody)."
        )

        return result

    @staticmethod
    def _count_tissues(tissue_rows: list) -> tuple[int, int]:
        """Return (distinct tissues with detected expression, distinct assayed).

        `tissue_expression` holds one row per tissue x antibody, many of them
        with a blank or "not detected" level, so its length is neither a
        tissue count nor an expression count.
        """
        not_detected = {"", "not detected", "none", "negative", "n/a", "undetected"}
        detected, assayed = set(), set()
        for row in tissue_rows or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("tissue_name") or "").strip().lower()
            if not name:
                continue
            assayed.add(name)
            level = str(row.get("expression_level") or "").strip().lower()
            # Levels arrive as "<type>: <level>", e.g. "expression: medium".
            level = level.rsplit(":", 1)[-1].strip()
            if level and level not in not_detected:
                detected.add(name)
        return len(detected), len(assayed)

    def _extract_ihc_images(self, root: ET.Element) -> List[Dict[str, Any]]:
        """Extract tissue immunohistochemistry (IHC) images based on actual HPA XML structure"""
        images = []

        # Find tissueExpression elements which contain IHC images
        for tissue_expr in root.findall(".//tissueExpression"):
            # Extract selected images from tissueExpression
            for image_elem in tissue_expr.findall(".//image"):
                image_type = image_elem.get("imageType", "")
                if image_type == "selected":
                    tissue_elem = image_elem.find("tissue")
                    image_url_elem = image_elem.find("imageUrl")

                    if tissue_elem is not None and image_url_elem is not None:
                        tissue_name = tissue_elem.text or ""
                        organ = tissue_elem.get("organ", "")
                        ontology_terms = tissue_elem.get("ontologyTerms", "")
                        image_url = image_url_elem.text or ""

                        images.append(
                            {
                                "image_type": "Immunohistochemistry",
                                "tissue_name": tissue_name,
                                "organ": organ,
                                "ontology_terms": ontology_terms,
                                "image_url": image_url,
                                "selected": True,
                            }
                        )

        return images

    def _extract_if_images(self, root: ET.Element) -> List[Dict[str, Any]]:
        """Extract subcellular immunofluorescence (IF) images from HPA XML.

        HPA moved immunofluorescence out of the old `<subcellularExpression>`
        element -- which no longer exists in the XML -- into
        `<cellExpression technology="ICC/IF">`. The previous selector therefore
        matched nothing and `if_images` came back empty for every gene, for a
        tool whose description promises "subcellular immunofluorescence" images
        (TP53 has 5 selected IF images, EGFR 10). Read the selected ICC/IF
        images from their current home: each carries an `imageUrl` and, on most,
        HPA's own caption in the `description` attribute, and the block's curated
        main/additional locations say what the staining shows.
        """
        images = []

        for cell_expr in root.findall(".//cellExpression"):
            if cell_expr.get("technology") != "ICC/IF":
                continue

            # The curated main/additional locations annotated for this ICC/IF
            # block (the per-sample `<data><location>` repeats carry no status).
            locations = []
            for loc in cell_expr.findall(".//data/location"):
                name = (loc.text or "").strip()
                if loc.get("status") and name and name not in locations:
                    locations.append(name)

            for image_elem in cell_expr.findall(".//image"):
                if image_elem.get("imageType") != "selected":
                    continue
                image_url_elem = image_elem.find("imageUrl")
                image_url = (
                    (image_url_elem.text or "").strip()
                    if image_url_elem is not None
                    else ""
                )
                if not image_url:
                    continue
                images.append(
                    {
                        "image_type": "Immunofluorescence",
                        "subcellular_location": "; ".join(locations),
                        "image_url": image_url,
                        "description": image_elem.get("description", ""),
                        "selected": True,
                    }
                )

        return images

    def _extract_antibodies(self, root: ET.Element) -> List[Dict[str, Any]]:
        """Extract the gene's validated HPA antibody records from the XML.

        The gene's antibodies are `<antibody id=...>` children of `<entry>`,
        each carrying HPA's accession, clonality (mAb/pAb), the atlas release
        version and date it first appeared in, and -- for some -- an RRID. The
        previous scan looked for an "antibody" attribute inside
        `<tissueExpression>`, found none (HPA uses no such attribute), and fell
        back to a single fabricated record:
        `{"antibody_id": "HPA_antibody", "applications": ["IHC", "IF"],
        "validation_status": "Available"}`. Both the applications list and the
        validation status were invented here -- HPA reports neither in this
        field -- so every call to this "antibody data" tool returned one
        made-up antibody and dropped the real ones (TP53 has 6, EGFR 17). Read
        the real records and report only what HPA actually states.
        """
        antibodies_data: List[Dict[str, Any]] = []
        entry = root.find(".//entry")
        if entry is None:
            return antibodies_data

        seen = set()
        for ab in entry.findall("antibody"):
            antibody_id = ab.get("id")
            if not antibody_id or antibody_id in seen:
                continue
            seen.add(antibody_id)
            record = {"antibody_id": antibody_id, "source": "HPA"}
            for attr, key in (
                ("clonality", "clonality"),
                ("releaseVersion", "release_version"),
                ("releaseDate", "release_date"),
                ("RRID", "rrid"),
            ):
                value = ab.get(attr)
                if value:
                    record[key] = value
            antibodies_data.append(record)

        return antibodies_data

    def _extract_expression_summary(self, root: ET.Element) -> Dict[str, Any]:
        """Extract expression summary information from actual HPA XML structure"""
        summary = {
            "tissue_specificity": "",
            "subcellular_location": [],
            "protein_class": [],
            "predicted_location": "",
            "tissue_expression_summary": "",
            "subcellular_expression_summary": "",
        }

        # Extract predicted location
        predicted_location_elem = root.find(".//predictedLocation")
        if predicted_location_elem is not None:
            summary["predicted_location"] = predicted_location_elem.text or ""

        # Extract tissue expression summary
        tissue_expr_elem = root.find(".//tissueExpression")
        if tissue_expr_elem is not None:
            tissue_summary_elem = tissue_expr_elem.find("summary")
            if tissue_summary_elem is not None:
                summary["tissue_expression_summary"] = tissue_summary_elem.text or ""

        # Extract subcellular (ICC/IF) summary and the curated locations.
        # HPA retired `<subcellularExpression>`; this data now lives under
        # `<cellExpression technology="ICC/IF">`, so the old selector left
        # `subcellular_expression_summary` blank and `subcellular_location`
        # empty on every gene -- while HPA plainly publishes both (TP53:
        # nucleoplasm/vesicles/cytosol). Read them from their current home.
        seen_locations = set()
        for cell_expr in root.findall(".//cellExpression"):
            if cell_expr.get("technology") != "ICC/IF":
                continue
            if not summary["subcellular_expression_summary"]:
                subcell_summary_elem = cell_expr.find("summary")
                if (
                    subcell_summary_elem is not None
                    and (subcell_summary_elem.text or "").strip()
                ):
                    summary["subcellular_expression_summary"] = (
                        subcell_summary_elem.text.strip()
                    )
            for loc in cell_expr.findall(".//data/location"):
                status = loc.get("status")
                name = (loc.text or "").strip()
                # Only the curated main/additional annotations carry a status;
                # the per-image/per-sample repeats do not and are skipped.
                if not status or not name:
                    continue
                key = (name, status)
                if key in seen_locations:
                    continue
                seen_locations.add(key)
                summary["subcellular_location"].append(
                    {
                        "location": name,
                        "status": status,
                        "go_id": loc.get("GOId", ""),
                    }
                )

        return summary

    def _extract_tissue_expression(self, root: ET.Element) -> List[Dict[str, Any]]:
        """Extract detailed tissue expression data from actual HPA XML structure"""
        tissue_data = []

        # Extract from tissueExpression data elements
        for tissue_expr in root.findall(".//tissueExpression"):
            for data_elem in tissue_expr.findall(".//data"):
                tissue_elem = data_elem.find("tissue")
                level_elem = data_elem.find("level")

                if tissue_elem is not None:
                    tissue_info = {
                        "tissue_name": tissue_elem.text or "",
                        "organ": tissue_elem.get("organ", ""),
                        "expression_level": "",
                    }

                    if level_elem is not None:
                        tissue_info["expression_level"] = (
                            level_elem.get("type", "") + ": " + (level_elem.text or "")
                        )

                    tissue_data.append(tissue_info)

        return tissue_data

    def _extract_cell_line_expression(self, root: ET.Element) -> List[Dict[str, Any]]:
        """Extract cell line expression data from actual HPA XML structure"""
        cell_line_data = []

        # Look for cell line expression in subcellular expression
        for subcell_expr in root.findall(".//subcellularExpression"):
            for data_elem in subcell_expr.findall(".//data"):
                cell_line_elem = data_elem.find("cellLine")
                if cell_line_elem is not None:
                    cell_info = {
                        "cell_line_name": cell_line_elem.get("name", "")
                        or (cell_line_elem.text or ""),
                        "expression_data": [],
                    }

                    if cell_info["expression_data"]:
                        cell_line_data.append(cell_info)

        return cell_line_data


# --- Legacy/Compatibility Tools ---


@register_tool("HPAGetGeneJSONTool")
class HPAGetGeneJSONTool(HPAJsonApiTool):
    """
    Enhanced legacy tool - Get basic gene information using Ensembl Gene ID.
    Now uses the efficient JSON API instead of search API.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ensembl_id = without_ensembl_version(arguments.get("ensembl_id"))
        if not ensembl_id:
            return {"status": "error", "error": "Parameter 'ensembl_id' is required"}

        # Use JSON API to get comprehensive information
        data = self._make_api_request(ensembl_id)

        if "error" in data:
            return data

        # The six keys below are the shape this tool has always returned and
        # they are unchanged, so nothing reading them breaks. What follows
        # them was being fetched and thrown away: `_make_api_request` pulls
        # HPA's whole record -- the comment above it says "comprehensive
        # information" -- and the compatibility shim kept six keys of it.
        #
        # For TP53 that discarded Disease involvement ["Cancer-related
        # genes", "Disease variant", "Li-Fraumeni syndrome", "Tumor
        # suppressor"], a Protein class listing "Potential drug targets",
        # the subcellular localisation, the chromosome and position, and the
        # antibodies HPA validated the staining with. A tool for "basic gene
        # information" that cannot say where the protein is or what disease
        # it is involved in is narrower than basic.
        return {
            "Ensembl": ensembl_id,
            "Gene": data.get("Gene", ""),
            "Gene synonym": data.get("Gene synonym", ""),
            "Uniprot": data.get("Uniprot", ""),
            "Biological process": data.get("Biological process", ""),
            "RNA tissue specific nTPM": data.get("RNA tissue specific nTPM", ""),
            "Gene description": data.get("Gene description"),
            "Chromosome": data.get("Chromosome"),
            "Position": data.get("Position"),
            "Protein class": data.get("Protein class"),
            "Disease involvement": data.get("Disease involvement"),
            "Molecular function": data.get("Molecular function"),
            "Subcellular location": data.get("Subcellular location"),
            "Subcellular main location": data.get("Subcellular main location"),
            "Secretome location": data.get("Secretome location"),
            "Evidence": data.get("Evidence"),
            "Antibody": data.get("Antibody"),
            "Antibody RRID": data.get("Antibody RRID"),
        }


@register_tool("HPAGetGeneXMLTool")
class HPAGetGeneXMLTool(HPASearchApiTool):
    """
    Legacy tool - Get gene TSV format data (alternative to XML).
    """

    #: The cell lines this tool has always meant to report, with the HPA
    #: download-column group each belongs to.
    #:
    #: It used to ask for ``cell_RNA_a549,cell_RNA_hela``. HPA has no
    #: per-cell-line column code -- the catalogue at the top of this file says
    #: so -- and it drops an unrecognised code without an error, so both were
    #: dropped from every request ever sent and the TSV came back with five
    #: columns where seven were asked for, with nothing saying two were
    #: missing. Measured live on 2026-12-29 for ENSG00000141510:
    #: ``columns=g,gs,up,upbp,rnatsm,cell_RNA_a549,cell_RNA_hela`` returns the
    #: header ``Gene, Gene synonym, Uniprot, Biological process, RNA tissue
    #: specific nTPM`` and no cell-line value at all, while
    #: ``cell_RNA_lung_cancer`` / ``cell_RNA_cervical_cancer`` return
    #: ``Cell line RNA - A-549 [nTPM] = 88.5`` and
    #: ``Cell line RNA - HeLa [nTPM] = 72.3``.
    CELL_LINE_COLUMNS = (
        ("A-549", "lung_cancer"),
        ("HeLa", "cervical_cancer"),
    )

    #: HPA's own column codes for the gene-identity fields, unchanged.
    GENE_COLUMNS = ("g", "gs", "up", "upbp", "rnatsm")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ensembl_id = without_ensembl_version(arguments.get("ensembl_id"))
        if not ensembl_id:
            return {"status": "error", "error": "Parameter 'ensembl_id' is required"}

        wanted_cell_lines = [name for name, _ in self.CELL_LINE_COLUMNS]
        groups = sorted({group for _, group in self.CELL_LINE_COLUMNS})
        columns = ",".join(
            [*self.GENE_COLUMNS, *(f"cell_RNA_{group}" for group in groups)]
        )
        result = self._make_api_request(ensembl_id, columns, format_type="tsv")

        if "error" in result:
            return result

        # A group column expands to every cell line of that cancer type (the
        # lung group alone is over 200), so narrow the table back to the two
        # lines this tool names rather than returning hundreds of columns.
        narrowed = self._narrow_tsv(
            result.get("tsv_data", ""),
            [f"Cell line RNA - {name} [nTPM]" for name in wanted_cell_lines],
        )
        return {
            "tsv_data": narrowed["tsv_data"],
            "columns": narrowed["columns"],
            "columns_not_served": narrowed["columns_not_served"],
            "expression_unit": "nTPM (normalized Transcripts Per Million)",
        }

    def _narrow_tsv(self, tsv_data: str, cell_line_labels: List[str]) -> Dict[str, Any]:
        """Keep the gene columns plus ``cell_line_labels``; say what is absent.

        Returns the narrowed TSV, its header labels, and the labels HPA did
        not serve -- never an empty column passed off as a measured one.
        """
        rows = list(csv.reader(io.StringIO(tsv_data), delimiter="\t"))
        if not rows:
            return {
                "tsv_data": tsv_data,
                "columns": [],
                "columns_not_served": list(cell_line_labels),
            }
        header = rows[0]
        keep = [
            index
            for index, label in enumerate(header)
            if not label.startswith("Cell line RNA - ") or label in cell_line_labels
        ]
        kept_labels = [header[index] for index in keep]
        missing = [label for label in cell_line_labels if label not in kept_labels]

        out = io.StringIO()
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        for row in rows:
            writer.writerow([row[index] if index < len(row) else "" for index in keep])
        return {
            "tsv_data": out.getvalue(),
            "columns": kept_labels,
            "columns_not_served": missing,
        }
