"""ProtVar API tools for contextualising human missense variants.

ProtVar (EBI) maps protein variants to genomic coordinates and provides
functional annotations, population frequencies, pathogenicity predictions
(AlphaMissense, EVE, ESM, SIFT, PolyPhen), and structural context.
"""

import json
import re
from typing import Any, Dict
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tooluniverse.tool_registry import register_tool

_BASE = "https://www.ebi.ac.uk/ProtVar/api"


def _get_json(url: str, timeout: int = 30) -> Any:
    req = Request(url, headers={"Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


@register_tool(
    "ProtVarTool",
    config={
        "name": "ProtVar_map_variant",
        "type": "ProtVarTool",
        "description": (
            "Map a human protein variant to genomic coordinates and get "
            "pathogenicity predictions (AlphaMissense, EVE, ESM, conservation). "
            "Accepted input formats: (1) protein variant 'ACCESSION CHANGE' e.g. "
            "'P04637 R175H'; (2) dbSNP rsID e.g. 'rs1799966'; "
            "(3) VCF-style genomic 'chr17 43057065 . T G'. "
            "Returns isoform mappings, consequence type, and variant effect scores."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "variant": {
                    "type": "string",
                    "description": (
                        "Variant identifier. Supported formats: "
                        "(1) Protein: 'UniProtAccession SingleLetterChange' e.g. 'P04637 R175H'; "
                        "(2) rsID: 'rs1799966'; "
                        "(3) VCF genomic: 'chr17 43057065 . REF ALT'. "
                        "Note: colon-separated 'chr:pos:ref:alt' format is NOT supported; "
                        "use space-separated VCF format instead."
                    ),
                },
                "assembly": {
                    "type": "string",
                    "description": "Genome assembly for genomic inputs/outputs: 'GRCh38' (default) or 'GRCh37'.",
                },
            },
            "required": ["variant"],
        },
        "test_examples": [{"variant": "P04637 R175H"}],
        "settings": {"base_url": _BASE, "timeout": 30},
    },
)
class ProtVarMapTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    @staticmethod
    def _normalize_variant(variant: str) -> str:
        """Convert colon-separated genomic 'chr:pos:ref:alt' to VCF 'chr pos . ref alt'."""

        if re.match(r"^chr\w+:\d+:[ACGT]+:[ACGT]+$", variant, re.IGNORECASE):
            parts = variant.split(":")
            if len(parts) == 4:
                return f"{parts[0]} {parts[1]} . {parts[2]} {parts[3]}"
        return variant

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        variant = arguments.get("variant", "").strip()
        if not variant:
            return {"status": "error", "error": "variant is required"}

        variant = self._normalize_variant(variant)
        assembly = arguments.get("assembly") or "GRCh38"

        base = self.tool_config.get("settings", {}).get("base_url", _BASE)
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))
        # ProtVar 2.x: GET /mapping?q=<input>&assembly=<GRCh38|GRCh37>. (The old
        # batch POST /mappings endpoint was removed when the API was restructured.)
        url = f"{base}/mapping?" + urlencode({"q": variant, "assembly": assembly})

        try:
            result = _get_json(url, timeout=timeout)
        except Exception as e:
            return {"status": "error", "error": f"ProtVar API error: {e}"}

        content = result.get("content") if isinstance(result, dict) else None
        inputs = content.get("inputs", []) if isinstance(content, dict) else []
        if not inputs:
            return {"status": "error", "error": f"No mapping found for '{variant}'"}

        # Surface any parser messages (e.g. unrecognised variant format).
        messages = [m for inp in inputs for m in (inp.get("messages") or [])]

        def _extract_isoform(iso, gene):
            entry = {
                "accession": iso.get("accession"),
                "canonical": iso.get("canonical"),
                "gene": gene.get("geneName"),
                "ensg": gene.get("ensg"),
                "consequence": iso.get("consequences"),
                "ref_aa": iso.get("refAA"),
                "alt_aa": iso.get("variantAA"),
                "position": iso.get("isoformPosition"),
                "codon_change": iso.get("codonChange"),
                "protein_name": iso.get("proteinName"),
                "cadd_score": gene.get("caddScore"),
                # The Ensembl transcripts (ENST) / proteins (ENSP) / exons (ENSE)
                # the variant falls on. ProtVar returns these per isoform and the
                # wrapper dropped them; they are part of the "isoform mappings"
                # the tool's description promises and the join to transcript-level
                # resources. R175H in P04637 maps to six ENST/ENSP pairs.
                "transcripts": iso.get("transcripts") or [],
            }
            am = iso.get("amScore")
            if am:
                entry["alphamissense"] = {
                    "score": am.get("amPathogenicity"),
                    "class": am.get("amClass"),
                    "classification_scope": "model_prediction",
                    "is_clinical_classification": False,
                    "class_thresholds": {
                        "likely_benign": "score < 0.34",
                        "ambiguous": "0.34 <= score <= 0.564",
                        "likely_pathogenic": "score > 0.564",
                    },
                }
            # ProtVar 2.x merges EVE/ESM-1v into a single popEveScore object.
            pev = iso.get("popEveScore")
            if pev:
                entry["eve_score"] = pev.get("eve")
                entry["esm1v_score"] = pev.get("esm1v")
                entry["popeve_score"] = pev.get("popeve")
            return entry

        mappings = []
        genomic: Dict[str, Any] = {}
        for inp in inputs:
            for gv in inp.get("derivedGenomicVariants", []):
                if not genomic:
                    genomic = {
                        "chr": gv.get("chromosome"),
                        "pos": gv.get("position"),
                        "ref": gv.get("refBase"),
                        "alt": gv.get("altBase"),
                    }
                for gene in gv.get("genes", []):
                    for iso in gene.get("isoforms", []):
                        mappings.append(_extract_isoform(iso, gene))

        if not mappings and not genomic:
            return {
                "status": "error",
                "error": f"No mapping found for '{variant}'"
                + (f": {messages[0]}" if messages else ""),
            }

        return {
            "status": "success",
            "data": {
                "input": variant,
                "assembly": assembly,
                "genomic_coordinates": genomic,
                "isoform_mappings": mappings,
                "messages": messages,
                "prediction_context": {
                    "interpretation": (
                        "AlphaMissense, EVE, ESM-1v, PopEVE, and CADD values are "
                        "computational model scores, not retrieved clinical "
                        "classifications or evidence of pathogenicity."
                    ),
                    "clinical_use_warning": (
                        "Do not substitute these predictions for ClinVar/ACMG "
                        "classification or professional clinical interpretation."
                    ),
                    "alphamissense_source": (
                        "https://github.com/google-deepmind/alphamissense"
                    ),
                    "alphamissense_threshold_source": (
                        "https://github.com/Ensembl/VEP_plugins/issues/668"
                    ),
                },
            },
        }


@register_tool(
    "ProtVarFunctionTool",
    config={
        "name": "ProtVar_get_function",
        "type": "ProtVarFunctionTool",
        "description": (
            "Get functional annotations for a protein position from ProtVar. "
            "Returns UniProt features (domains, active sites, PTMs), protein "
            "function description, and structural context at the queried position."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "accession": {
                    "type": "string",
                    "description": "UniProt accession (e.g. 'P04637' for TP53).",
                },
                "position": {
                    "type": "integer",
                    "description": "Amino acid position in the protein (1-based).",
                },
                "variant_aa": {
                    "type": "string",
                    "description": (
                        "Single-letter code for the variant amino acid "
                        "(e.g. 'H' for histidine). Optional but recommended."
                    ),
                },
            },
            "required": ["accession", "position"],
        },
        "settings": {"base_url": _BASE, "timeout": 30},
    },
)
class ProtVarFunctionTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        acc = arguments.get("accession", "").strip()
        pos = arguments.get("position")
        if not acc or pos is None:
            return {"status": "error", "error": "accession and position are required"}

        base = self.tool_config.get("settings", {}).get("base_url", _BASE)
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        url = f"{base}/function/{acc}/{pos}"
        variant_aa = arguments.get("variant_aa", "").strip()
        if variant_aa:
            url += f"?variantAA={variant_aa}"

        try:
            result = _get_json(url, timeout=timeout)
        except Exception as e:
            return {"status": "error", "error": f"ProtVar API error: {e}"}

        if not isinstance(result, dict):
            return {
                "status": "error",
                "error": f"No ProtVar function annotation for {acc} position {pos}",
            }

        alternative_names = result.get("alternativeNames") or []
        if isinstance(alternative_names, str):
            # ProtVar 2.x currently serializes this field as a semicolon-delimited
            # string, while older payloads and the conceptual model use a list.
            # Normalize both forms to the documented list without losing names.
            alternative_names = [
                name.strip() for name in alternative_names.split(";") if name.strip()
            ]
        elif not isinstance(alternative_names, list):
            alternative_names = [alternative_names]

        # Extract key information
        data = {
            "accession": result.get("accession"),
            "position": result.get("position"),
            "variant_aa": variant_aa or None,
            "protein_name": result.get("name"),
            # ProtVar 2.x uses ``gene``; older payloads used ``geneNames``.
            "gene_names": result.get("gene") or result.get("geneNames") or [],
            "protein_existence": result.get("proteinExistence"),
            "alternative_names": alternative_names,
            "database_references": result.get("dbReferences") or [],
            # Preserve the structural and predictive annotations returned by
            # /function. The former wrapper silently discarded all of these.
            "pockets": result.get("pockets") or [],
            "interactions": result.get("interactions") or [],
            "conservation_score": result.get("conservScore"),
            "esm_score": result.get("esmScore"),
            "eve_score": result.get("eveScore"),
            "population_eve_score": result.get("popEveScore"),
            "foldx_predictions": result.get("foldxs") or [],
            "m3d_predictions": result.get("m3dPred"),
        }

        # Extract features at this position. Use `or []` throughout: the upstream
        # UniProt-derived payload may carry explicit null for an absent list,
        # which `.get(key, [])` would not catch (it returns the null).
        features = []
        for f in result.get("features") or []:
            features.append(
                {
                    "type": f.get("type"),
                    "category": f.get("category"),
                    "description": f.get("description"),
                    "begin": f.get("begin"),
                    "end": f.get("end"),
                }
            )
        data["features"] = features

        # Extract function comments
        comments = []
        for c in result.get("comments") or []:
            ctype = c.get("type")
            if ctype == "FUNCTION":
                for t in c.get("text") or []:
                    comments.append({"type": ctype, "value": t.get("value")})
            elif ctype == "CATALYTIC_ACTIVITY":
                rxn = c.get("reaction") or {}
                if rxn:
                    comments.append({"type": ctype, "value": rxn.get("name")})
            elif ctype in ("SUBCELLULAR_LOCATION", "DISEASE", "TISSUE_SPECIFICITY"):
                for t in c.get("text") or []:
                    comments.append({"type": ctype, "value": t.get("value")})
        data["comments"] = comments

        metadata = {
            "source": "ProtVar /function",
            "pocket_count": len(data["pockets"]),
            "interaction_count": len(data["interactions"]),
            "foldx_prediction_count": len(data["foldx_predictions"]),
            "variant_specific_predictions_requested": bool(variant_aa),
            "prediction_fields_present": {
                "conservation": data["conservation_score"] is not None,
                "esm": data["esm_score"] is not None,
                "eve": data["eve_score"] is not None,
                "population_eve": data["population_eve_score"] is not None,
                "foldx": bool(data["foldx_predictions"]),
                "m3d": data["m3d_predictions"] is not None,
            },
        }
        if not variant_aa:
            metadata["warning"] = (
                "variant_aa was not supplied. ProtVar returns position-level "
                "context, but omits mutation-specific ESM, EVE, PopEVE, FoldX, "
                "and M3D predictions. Pass variant_aa to request those scores."
            )

        return {
            "status": "success",
            "data": data,
            "metadata": metadata,
        }


MAX_XREFS_PER_VARIANT = 25


def _population_entry(v: Dict[str, Any]) -> Dict[str, Any]:
    """Reduce one ProtVar population variant record to the fields users need."""
    locations = v.get("genomicLocation")
    if not isinstance(locations, list):
        locations = [locations] if locations else []
    predictions = []
    for p in v.get("predictions") or []:
        entry = {
            "algorithm": p.get("predAlgorithmNameType"),
            "prediction": p.get("predictionValType"),
            "score": p.get("score"),
        }
        if entry not in predictions:
            predictions.append(entry)
    xrefs = [
        {"database": x.get("name"), "id": x.get("id"), "url": x.get("url")}
        for x in v.get("xrefs") or []
    ]
    diseases = []
    for a in v.get("association") or []:
        name = a.get("name")
        if name and a.get("disease") is not False and name not in diseases:
            diseases.append(name)
    return {
        "source": v.get("sourceType") or v.get("type"),
        "wild_type": v.get("wildType"),
        "alt_sequence": v.get("alternativeSequence"),
        "consequence": v.get("consequenceType"),
        "codon": v.get("codon"),
        "genomic_location": locations[0] if locations else None,
        "genomic_locations": locations,
        "cytogenetic_band": v.get("cytogeneticBand"),
        "clinical_significance": [
            {"type": c.get("type"), "sources": c.get("sources") or []}
            for c in v.get("clinicalSignificances") or []
        ],
        "frequencies": [
            {
                "population": pf.get("populationName"),
                "frequency": pf.get("frequency"),
                "source": pf.get("source"),
            }
            for pf in v.get("populationFrequencies") or []
        ],
        "predictions": predictions,
        "diseases": diseases,
        "xref_count": len(xrefs),
        "xrefs": xrefs[:MAX_XREFS_PER_VARIANT],
    }


@register_tool(
    "ProtVarPopulationTool",
    config={
        "name": "ProtVar_get_population",
        "type": "ProtVarPopulationTool",
        "description": (
            "Get the known variants at a protein position from ProtVar's "
            "population observations: one row per amino-acid change with its "
            "consequence, clinical significance (ClinVar/UniProt/Ensembl), "
            "population allele frequencies (gnomAD, ClinVar MAF), SIFT/PolyPhen "
            "predictions, associated diseases and cross-references. Only "
            "accession and position are needed. Add genomic_variant "
            "(chr-pos-ref-alt) to also get the gnomAD per-allele frequencies "
            "at that genomic position plus the chromosome and genomic "
            "coordinate; the variant list itself is the same either way."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "accession": {
                    "type": "string",
                    "description": "UniProt accession (e.g. 'P22304' for IDS).",
                },
                "position": {
                    "type": "integer",
                    "description": "Amino acid position in the protein (1-based).",
                },
                "genomic_variant": {
                    "type": "string",
                    "description": (
                        "Optional GRCh38 variant as 'chr-pos-ref-alt' (e.g. "
                        "'17-7675089-G-A'). It does not filter the variant "
                        "list -- the same rows come back with or without it. "
                        "What it adds is the gnomAD per-allele frequency "
                        "block (allele_frequencies) and the chromosome and "
                        "genomic_position for that coordinate, which are "
                        "null/empty otherwise. ProtVar ignores a value it "
                        "cannot place and answers as if none were given; the "
                        "reply then says genomic_variant_recognized: false."
                    ),
                },
            },
            "required": ["accession", "position"],
        },
        "settings": {"base_url": _BASE, "timeout": 30},
    },
)
class ProtVarPopulationTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        acc = arguments.get("accession", "").strip()
        pos = arguments.get("position")
        gvar = arguments.get("genomic_variant")
        gvar = gvar.strip() if isinstance(gvar, str) else None
        if not acc or pos is None:
            return {
                "status": "error",
                "error": "accession and position are required",
            }

        base = self.tool_config.get("settings", {}).get("base_url", _BASE)
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        url = f"{base}/population/{acc}/{pos}"
        # ProtVar's own OpenAPI spec declares exactly one query parameter for
        # this endpoint: genomicVariant, a chr-pos-ref-alt string. The
        # genomicLocation=<int> this tool used to send was not among them, and
        # ProtVar drops query parameters it does not know without a word, so
        # every answer was the unfiltered one with the input echoed back.
        if gvar:
            url += f"?genomicVariant={quote(gvar, safe='')}"

        try:
            result = _get_json(url, timeout=timeout)
        except Exception as e:
            return {"status": "error", "error": f"ProtVar API error: {e}"}

        # ProtVar 2.x returns one flat variants list for the position; the
        # 1.x keys below are read too so an old-shape payload still parses.
        items = list(result.get("variants") or [])
        for key in ("proteinColocatedVariant", "genomicColocatedVariant"):
            legacy = result.get(key) or []
            items.extend(legacy if isinstance(legacy, list) else [legacy])
        variants = [_population_entry(v) for v in items if isinstance(v, dict)]

        # These three come back null/empty unless a genomicVariant ProtVar
        # recognises was sent, and were dropped altogether before -- freqMap is
        # the gnomAD per-allele frequency at the genomic position, which is
        # what a caller asking for "population" data is usually after.
        chromosome = result.get("chromosome")
        genomic_position = result.get("genomicPosition")
        freq_map = result.get("freqMap") or {}

        data: Dict[str, Any] = {
            "accession": acc,
            "position": pos,
            "genomic_variant": gvar,
            "chromosome": chromosome,
            "genomic_position": genomic_position,
            "alt_base": result.get("altBase"),
            "allele_frequencies": freq_map,
            "colocated_variants": variants,
        }

        notes = []
        if gvar is not None:
            # ProtVar falls back to the unfiltered answer for a variant it
            # cannot place, with chromosome left null, so a typo or a wrong
            # build would otherwise look like a clean hit.
            recognized = chromosome is not None
            data["genomic_variant_recognized"] = recognized
            if not recognized:
                notes.append(
                    f"ProtVar did not recognise genomic_variant '{gvar}' and "
                    "answered for the whole protein position instead: "
                    "chromosome, genomic_position and allele_frequencies are "
                    "empty. Expected format is GRCh38 'chr-pos-ref-alt', e.g. "
                    "'17-7675089-G-A'."
                )
        else:
            data["genomic_variant_recognized"] = None
        if "genomic_location" in arguments:
            notes.append(
                "genomic_location was ignored: ProtVar never accepted it. Pass "
                "genomic_variant as 'chr-pos-ref-alt' (e.g. '17-7675089-G-A') "
                "to get allele_frequencies."
            )
        if notes:
            data["note"] = " ".join(notes)

        return {"status": "success", "data": data}
