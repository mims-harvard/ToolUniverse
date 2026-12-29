"""
Mutalyzer API tool for ToolUniverse.

Mutalyzer is a suite of programs for HGVS variant nomenclature checking,
normalization, and coordinate conversion. It validates variant descriptions
against reference sequences and provides protein-level predictions.

API: https://mutalyzer.nl/api
No authentication required.
"""

import re
import requests
from typing import Dict, Any, Optional, Tuple
from .base_tool import BaseTool
from .http_utils import quote_value
from .tool_registry import register_tool

MUTALYZER_BASE = "https://mutalyzer.nl/api"

# A protein-level HGVS description: an accession, ":p." and a change.
# Used only to tell a description Mutalyzer could never parse from one it
# parsed and simply had no DNA answer for -- see _back_translate.
_PROTEIN_HGVS = re.compile(r"^[A-Za-z][A-Za-z0-9_.]*\s*:\s*p\.\S+$")


@register_tool("MutalyzerTool")
class MutalyzerTool(BaseTool):
    """
    Tool for HGVS variant nomenclature validation and normalization
    using the Mutalyzer API.

    Supports: normalize (validate + predict protein), back_translate
    (protein to DNA variants), description_to_model (parse HGVS to
    structured model).

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "normalize"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Mutalyzer API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Mutalyzer API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Mutalyzer API. Check network connectivity.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Mutalyzer: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to the appropriate Mutalyzer endpoint."""
        if self.endpoint_type == "normalize":
            return self._normalize(arguments)
        elif self.endpoint_type == "back_translate":
            return self._back_translate(arguments)
        elif self.endpoint_type == "description_to_model":
            return self._description_to_model(arguments)
        return {
            "status": "error",
            "error": f"Unknown endpoint type: {self.endpoint_type}",
        }

    def _metadata(self, variant: str) -> Dict[str, Any]:
        return {"source": "Mutalyzer", "api_version": "3", "query_variant": variant}

    def _fetch(self, path: str, variant: str) -> Tuple[Any, Optional[Dict[str, Any]]]:
        """``(payload, refusal)`` for one Mutalyzer GET.

        Mutalyzer answers an invalid or non-retrievable description with
        HTTP 422 and a `custom` body carrying the specific diagnostics
        (ESYNTAXUEOF "Unexpected end of input", ERETR "could not be
        retrieved; invalid reference", ...). resp.raise_for_status() reduces
        that to an opaque "422 Client Error", dropping the very validation
        result this tool exists to report.

        #1194 surfaced those diagnostics on the normalize path only, so the
        other two modes still lost them -- confirmed live on the same input:
        Mutalyzer_normalize_variant "not-an-hgvs" answers
        {"error": "Errors encountered. Check the 'custom' field.",
         "error_details": [{"code": "ESYNTAXUEOF", ...}]} while
        Mutalyzer_parse_hgvs "not-an-hgvs" answered "Unexpected error querying
        Mutalyzer: 422 Client Error: UNPROCESSABLE ENTITY for url: ...". The
        422 body carries the same custom.errors on both, so the handling
        belongs here, shared by every mode. (The old success-path
        `custom.errors` read was dead code: a 200 never carries a `custom` key.)
        """
        resp = requests.get(
            f"{MUTALYZER_BASE}/{path}/{quote_value(variant)}", timeout=self.timeout
        )
        try:
            data = resp.json()
        except ValueError:
            resp.raise_for_status()
            raise
        if resp.status_code >= 400:
            custom = data.get("custom") if isinstance(data, dict) else None
            raw_errors = custom.get("errors", []) if isinstance(custom, dict) else []
            error_details = [
                {"code": e.get("code"), "details": e.get("details")}
                for e in raw_errors
                if isinstance(e, dict)
            ]
            if error_details:
                return data, {
                    "status": "error",
                    "error": (
                        data.get("message")
                        if isinstance(data, dict) and data.get("message")
                        else "Mutalyzer rejected the variant description"
                    ),
                    "error_details": error_details,
                    "metadata": self._metadata(variant),
                }
            resp.raise_for_status()
        return data, None

    def _normalize(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and normalize an HGVS variant description."""
        variant = arguments.get("variant", "")
        if not variant:
            return {"status": "error", "error": "variant parameter is required"}

        data, refusal = self._fetch("normalize", variant)
        if refusal:
            return refusal

        result = {
            "input_description": data.get("input_description"),
            "corrected_description": data.get("corrected_description"),
            "normalized_description": data.get("normalized_description"),
            "gene_id": data.get("gene_id"),
        }

        # Extract protein prediction if available
        protein = data.get("protein")
        if protein:
            result["protein"] = {
                "description": protein.get("description"),
                "reference_sequence": protein.get("reference"),
                "predicted_sequence": protein.get("predicted"),
            }

        # Extract RNA description if available
        rna = data.get("rna")
        if rna:
            result["rna_description"] = rna.get("description")

        # Notices (not errors) raised during normalisation.
        infos = data.get("infos", [])
        if infos:
            result["infos"] = infos

        return {
            "status": "success",
            "data": result,
            "metadata": self._metadata(variant),
        }

    def _reference_species(self, accession: str) -> Optional[Dict[str, Any]]:
        """What Mutalyzer knows about a reference accession, or None.

        Only consulted when back_translate came back empty, so it costs a
        request only on the path that would otherwise be unexplained.
        `related_references` names the assemblies the accession belongs to,
        which is how a non-human reference is told from an unknown one --
        confirmed live that NP_999999.1 is not a nonexistent accession at all
        but a RAT one (gene Or2v1, assemblies GRCr8 and SHRSP_T2T), while
        NP_002993.1 carries GRCh38.p14 / GRCh37.p13 / T2T-CHM13v2.0.
        """
        try:
            resp = requests.get(
                f"{MUTALYZER_BASE}/related_references/{quote_value(accession)}",
                timeout=self.timeout,
            )
            if resp.status_code >= 400:
                return None
            data = resp.json()
        except (requests.exceptions.RequestException, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        assemblies = [
            a.get("name")
            for a in (data.get("assemblies") or [])
            if isinstance(a, dict) and a.get("name")
        ]
        genes = [
            g.get("name")
            for g in (data.get("genes") or [])
            if isinstance(g, dict) and g.get("name")
        ]
        if not assemblies and not genes:
            return None
        return {"assemblies": assemblies, "genes": genes}

    def _back_translate(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a protein variant description to possible DNA-level variants."""
        variant = arguments.get("variant", "")
        if not variant:
            return {"status": "error", "error": "variant parameter is required"}

        # Mutalyzer answers a description it cannot use with HTTP 200 and an
        # empty list, so raise_for_status passed and the wrapper reported
        # `status: success, count: 0` for all of "there is no DNA description
        # for this amino-acid change", "that accession is not the one you
        # meant" and "that is not HGVS at all" -- confirmed live: both
        # back_translate/not-an-hgvs and back_translate/NP_999999.1:p.Asp92Tyr
        # return 200 [], while NP_002993.1:p.Asp92Tyr returns
        # ["NM_003002.4:c.(274G>T)"]. A description that is not protein HGVS at
        # all is refused here rather than answered with an empty success.
        if not _PROTEIN_HGVS.match(str(variant).strip()):
            return {
                "status": "error",
                "error": (
                    f"'{variant}' is not a protein-level HGVS description. "
                    "back_translate takes '<protein accession>:p.<change>' "
                    "(e.g. NP_002993.1:p.Asp92Tyr); Mutalyzer answers anything "
                    "else with an empty list, which is indistinguishable from "
                    "'this change has no DNA description'. Use "
                    "Mutalyzer_normalize_variant to validate a coding or "
                    "genomic description instead."
                ),
                "metadata": self._metadata(variant),
            }

        data, refusal = self._fetch("back_translate", variant)
        if refusal:
            return refusal

        # API returns a list of possible DNA-level descriptions
        descriptions = data if isinstance(data, list) else [data]

        result = {
            "input_protein_variant": variant,
            "dna_descriptions": descriptions,
            "count": len(descriptions),
        }
        if not descriptions:
            # Well-formed and still empty: say which of the remaining cases it
            # is, using the reference Mutalyzer itself resolves.
            accession = str(variant).split(":", 1)[0].strip()
            reference = self._reference_species(accession)
            if reference is None:
                result["empty_result_reason"] = (
                    f"Mutalyzer returned no DNA description and does not resolve the "
                    f"reference '{accession}' to any assembly, so this empty result "
                    "is attributable to the accession rather than to the amino-acid "
                    "change. Check the protein accession."
                )
            else:
                result["reference"] = {"accession": accession, **reference}
                result["empty_result_reason"] = (
                    f"Mutalyzer resolves '{accession}' (assemblies: "
                    f"{', '.join(reference['assemblies']) or 'none reported'}) but "
                    "returned no DNA description for this amino-acid change. Note "
                    "that back_translate answers only for references it can map to a "
                    "coding sequence; a non-human reference, or a change that no "
                    "single-nucleotide substitution produces, comes back empty. This "
                    "is NOT evidence that the change cannot occur."
                )

        return {
            "status": "success",
            "data": result,
            "metadata": self._metadata(variant),
        }

    def _description_to_model(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Parse an HGVS description into a structured model."""
        variant = arguments.get("variant", "")
        if not variant:
            return {"status": "error", "error": "variant parameter is required"}

        data, refusal = self._fetch("description_to_model", variant)
        if refusal:
            return refusal

        return {
            "status": "success",
            "data": {
                "input_description": variant,
                "model": data,
            },
            "metadata": self._metadata(variant),
        }
