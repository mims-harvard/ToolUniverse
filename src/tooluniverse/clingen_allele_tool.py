"""
ClinGen Allele Registry Tool - Canonical Allele Identifiers

The ClinGen Allele Registry assigns globally unique canonical allele identifiers
(CA IDs) to genetic variants. It links variants across databases (ClinVar, dbSNP,
COSMIC, gnomAD, ExAC) and provides standardized HGVS nomenclature.

API: https://reg.clinicalgenome.org/ (also reg.genome.network)
Reference: Pawliczek et al. (2018) Human Mutation
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

CLINGEN_REG_BASE = "https://reg.clinicalgenome.org"

# The registry reports every coordinate in interbase (0-based, half-open) form:
# for NM_000059.3:c.1234C>G the GRCh38 row is start=32332711 / end=32332712,
# while the same record's own MyVariantInfo_hg38 cross-reference is
# chr13:g.32332712C>G. Reading `start` as a genomic position is therefore off by
# one. Emit this label on every row that carries start/end so the convention
# travels with the numbers instead of living only in documentation.
COORDINATE_SYSTEM = (
    "0-based interbase (half-open); start is 0-based, end is exclusive - "
    "the 1-based genomic position is start+1"
)


@register_tool("ClinGenAlleleTool")
class ClinGenAlleleTool(BaseTool):
    """Look up canonical allele identifiers and cross-database links."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def _lookup_hgvs(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Look up a variant by HGVS expression to get canonical allele ID."""
        hgvs = params.get("hgvs", "")
        if not hgvs:
            return {"status": "error", "error": "hgvs parameter is required"}

        resp = self.session.get(
            f"{CLINGEN_REG_BASE}/allele",
            params={"hgvs": hgvs},
            timeout=30,
        )
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"No allele found for HGVS: {hgvs}",
            }
        if resp.status_code != 200:
            body = resp.text[:300]
            return {
                "status": "error",
                "error": f"ClinGen lookup failed: HTTP {resp.status_code} - {body}",
            }

        data = resp.json()
        # Check for error responses (e.g., incorrect reference allele)
        if "errorType" in data:
            return {
                "status": "error",
                "error": f"{data.get('errorType')}: {data.get('message', data.get('description', ''))}",
            }

        return self._format_allele(data)

    def _get_allele(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed information for a canonical allele by CA ID."""
        ca_id = params.get("ca_id") or params.get("allele_id", "")
        if not ca_id:
            return {
                "status": "error",
                "error": "ca_id (or allele_id) parameter is required",
            }

        url = f"{CLINGEN_REG_BASE}/allele/{ca_id}"
        resp = self.session.get(url, timeout=30)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"Allele '{ca_id}' not found",
            }
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"ClinGen request failed: HTTP {resp.status_code}",
            }

        return self._format_allele(resp.json())

    def _format_allele(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Format allele response into structured result."""
        allele_id = data.get("@id", "")
        ca_id = allele_id.split("/")[-1] if allele_id else None

        # Extract external records
        ext = data.get("externalRecords", {})
        external_ids = {}
        external_details = {}
        for db_name, records in ext.items():
            if isinstance(records, list):
                external_ids[db_name] = [
                    r.get("id") or r.get("preferredName") or r.get("@id", "")
                    for r in records
                ]
                external_details[db_name] = records

        # Extract genomic coordinates
        genomic = []
        for ga in data.get("genomicAlleles") or []:
            # `referenceGenome`, `chromosome` and `referenceSequence` live on the
            # parent genomicAlleles[i] object, not on the inner coordinates[j]
            # dict -- the inner dict only has start/end/allele/referenceAllele.
            for coord in ga.get("coordinates") or []:
                genomic.append(
                    {
                        "chromosome": ga.get("chromosome"),
                        "start": coord.get("start"),
                        "end": coord.get("end"),
                        "allele": coord.get("allele"),
                        "reference_allele": coord.get("referenceAllele"),
                        "reference_genome": ga.get("referenceGenome"),
                        "hgvs": ga.get("hgvs") or [],
                        # RefSeqGene/LRG rows carry no referenceGenome and no
                        # chromosome, so referenceSequence is the only thing that
                        # identifies the frame these coordinates are counted in.
                        "reference_sequence": ga.get("referenceSequence"),
                        "coordinate_system": COORDINATE_SYSTEM,
                    }
                )

        # Extract transcript alleles. Upstream carries a `referenceSequence`
        # per transcript, which pins the RS accession the HGVS is expressed
        # against. Rows whose raw `coordinates` are passed through get the same
        # coordinate-system label as the genomic rows.
        # A canonical allele carries one transcript allele per transcript of
        # every overlapping gene (TP53 c.743G>A has 65), and upstream flags the
        # clinically canonical one with a `MANE` object. Without that flag a
        # caller has no way to tell which of 65 rows is the MANE Select
        # transcript, so read it per row and surface the MANE Select row
        # separately. `maneStatus` is "MANE Select" or "MANE Plus Clinical";
        # `nucleotide`/`protein` each carry the RefSeq and Ensembl HGVS.
        transcripts = []
        for ta in data.get("transcriptAlleles") or []:
            hgvs_list = ta.get("hgvs") or []
            coordinates = ta.get("coordinates") or []
            mane = ta.get("MANE") or {}
            nucleotide = mane.get("nucleotide") or {}
            mane_protein = mane.get("protein") or {}
            transcripts.append(
                {
                    "hgvs": hgvs_list,
                    "gene_symbol": ta.get("geneSymbol"),
                    "protein_effect": ta.get("proteinEffect", {}).get("hgvs")
                    if ta.get("proteinEffect")
                    else None,
                    "protein_effect_details": ta.get("proteinEffect"),
                    "coordinates": coordinates,
                    "gene": ta.get("gene"),
                    "gene_ncbi_id": ta.get("geneNCBI_id"),
                    "reference_sequence": ta.get("referenceSequence"),
                    "mane_status": mane.get("maneStatus"),
                    "mane_version": mane.get("maneVersion"),
                    "mane_refseq_hgvs": (nucleotide.get("RefSeq") or {}).get("hgvs"),
                    "mane_ensembl_hgvs": (nucleotide.get("Ensembl") or {}).get("hgvs"),
                    "mane_refseq_protein_hgvs": (mane_protein.get("RefSeq") or {}).get(
                        "hgvs"
                    ),
                    "mane_ensembl_protein_hgvs": (
                        mane_protein.get("Ensembl") or {}
                    ).get("hgvs"),
                }
            )
            if coordinates:
                transcripts[-1]["coordinate_system"] = COORDINATE_SYSTEM

        mane_select = next(
            (t for t in transcripts if t.get("mane_status") == "MANE Select"),
            None,
        )

        result = {
            "ca_id": ca_id,
            # The registry classifies the allele itself ("nucleotide" vs
            # "amino-acid-change"); it was being dropped from the response.
            "allele_type": data.get("type"),
            "community_standard_title": data.get("communityStandardTitle", []),
            "external_records": external_ids,
            "external_record_details": external_details,
            "external_record_count": sum(
                len(records) for records in external_details.values()
            ),
            "genomic_alleles": genomic,
            "genomic_allele_count": len(genomic),
            "transcript_alleles": transcripts,
            "transcript_allele_count": len(transcripts),
            # The clinically canonical transcript, surfaced out of the up-to-65
            # transcript alleles so a caller need not know MANE to find it.
            "mane_select_transcript": mane_select,
        }
        return {
            "status": "success",
            "data": result,
            "metadata": {"ca_id": ca_id},
        }

    def run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.tool_config.get("fields", {}).get("operation", "")
        if operation == "lookup_hgvs":
            return self._lookup_hgvs(params)
        if operation == "get_allele":
            return self._get_allele(params)
        return {"status": "error", "error": f"Unknown operation: {operation}"}
