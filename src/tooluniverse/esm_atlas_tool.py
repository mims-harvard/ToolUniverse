"""
ESM Metagenomic Atlas Tool

Access to the ESM Protein Atlas, the successor to the ESM Metagenomic Atlas:
a database of ESMFold-predicted structures for metagenomic and reference
proteins that have no experimental structure and often no close homolog in
UniProt. It is the structural counterpart to AlphaFold DB for the "dark"
proteome.

This tool looks up *pre-computed* Atlas records:
  - ``get_structure``  : the predicted 3D coordinates (PDB or mmCIF text)
  - ``get_confidence`` : per-residue pLDDT and global pTM
  - ``get_sequence``   : the amino-acid sequence of the Atlas protein

It is distinct from ``ESMFold_predict_structure`` (which folds an arbitrary
sequence you supply on the fly) and from the ``Foldseek_*`` tools (which
*search* the Atlas by structure); use this tool when you already have an
identifier and want its deposited Atlas model, confidence or sequence.

Backend
-------
``api.esmatlas.com`` was retired and answers ``410 Gone`` for every path. Its
own 410 body names the replacements, and this module uses both:

* The **ESM Protein Atlas API** at ``https://biohub.ai/esm/protein/api/v1alpha1``
  is public and needs no key. It identifies a protein by ``protein_hash``, the
  MD5 of its amino-acid sequence, so this tool reaches it from a sequence (MD5
  computed here, no request), from a UniProt accession (one resolver call), or
  from a hash directly. One ``GET /proteins/{hash}`` carries the sequence, the
  PDB text, the per-residue pLDDT and the pTM, so all three operations are
  served by it.

* The **legacy MGnify fetch** at
  ``https://biohub.ai/api/data/esm-atlas/v1/fetchPredictedStructure/{MGYP...}``
  is the only route that still accepts an ``MGYP`` accession, and it is the
  only Atlas endpoint that requires a key (``ESM_API_KEY``, from
  https://biohub.ai/api-access/api-keys). It serves structure only, so this
  module derives the sequence and the pLDDT from the returned PDB for the other
  two operations.

pLDDT is on a 0-1 scale on both routes, which is the scale the retired API used
too, so stored thresholds keep their meaning. Every success says which route
answered under ``source_api``.

Reference: Lin et al., "Evolutionary-scale prediction of atomic-level protein
structure with a language model", Science 2023 (PMID: 36927031).
"""

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .credentials import get_credential
from .tool_registry import register_tool

ATLAS_API = "https://biohub.ai/esm/protein/api/v1alpha1"
LEGACY_MGYP_STRUCTURE = (
    "https://biohub.ai/api/data/esm-atlas/v1/fetchPredictedStructure"
)
API_KEY_NAME = "ESM_API_KEY"
API_KEY_URL = "https://biohub.ai/api-access/api-keys"

_HASH_RE = re.compile(r"^[0-9a-f]{32}$")
# The legacy endpoint documents MGYP followed by exactly twelve digits and
# rejects anything else with 400, so reject it here instead of spending a call.
_MGYP_RE = re.compile(r"^MGYP\d{12}$")

_THREE_TO_ONE = {
    "ALA": "A",
    "ARG": "R",
    "ASN": "N",
    "ASP": "D",
    "CYS": "C",
    "GLN": "Q",
    "GLU": "E",
    "GLY": "G",
    "HIS": "H",
    "ILE": "I",
    "LEU": "L",
    "LYS": "K",
    "MET": "M",
    "PHE": "F",
    "PRO": "P",
    "SER": "S",
    "THR": "T",
    "TRP": "W",
    "TYR": "Y",
    "VAL": "V",
    "SEC": "U",
    "PYL": "O",
    "MSE": "M",
}


def sequence_hash(sequence: str) -> str:
    """The Atlas ``protein_hash``: the MD5 of the bare amino-acid sequence.

    Verified against the live API: ``GET /uniprot/P69905`` returns both the
    sequence and the hash, and the hash is the MD5 of that sequence. Computing
    it here means a caller who already has the sequence needs no lookup call.
    """
    return hashlib.md5(sequence.strip().upper().encode()).hexdigest()


def _clean_sequence(raw: Any) -> str:
    """Strip FASTA headers, whitespace and digits from a pasted sequence."""
    body = [line for line in str(raw).splitlines() if not line.startswith(">")]
    return "".join(ch for ch in "".join(body).upper() if ch.isalpha())


def parse_pdb_backbone(pdb_text: str) -> Tuple[str, List[Optional[float]]]:
    """Read the one-letter sequence and the per-residue pLDDT out of PDB text.

    The legacy MGnify route serves structure only, so ``get_sequence`` and
    ``get_confidence`` have to come from the coordinates. ESMFold writes the
    per-residue pLDDT into the B-factor column on a 0-1 scale, and one CA atom
    stands for one residue.

    Checked against a public Atlas record, whose JSON carries both the PDB text
    and the API's own ``sequence`` and ``residues_plddt``: the sequence read
    back is identical, and the pLDDT agrees to within 0.005, which is the width
    of the B-factor column's two decimal places rather than a disagreement. The
    values returned here are therefore good to two decimals, and callers are
    told so.
    """
    sequence: List[str] = []
    plddt: List[Optional[float]] = []
    for line in pdb_text.splitlines():
        if not line.startswith("ATOM") or line[12:16].strip() != "CA":
            continue
        sequence.append(_THREE_TO_ONE.get(line[17:20].strip().upper(), "X"))
        try:
            plddt.append(round(float(line[60:66]), 2))
        except ValueError:
            plddt.append(None)
    return "".join(sequence), plddt


@register_tool("ESMAtlasTool")
class ESMAtlasTool(BaseTool):
    """Look up ESM Protein Atlas records.

    One class serves three operations, each registered as its own wrapper and
    selected through ``fields.operation`` in the tool config:
      - ``get_structure``  : predicted coordinates (PDB / mmCIF text)
      - ``get_confidence`` : per-residue pLDDT and pTM
      - ``get_sequence``   : the Atlas protein's amino-acid sequence
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = tool_config.get("fields", {}).get("operation", "get_structure")

    # ------------------------------------------------------------------
    # transport
    # ------------------------------------------------------------------

    def _get(
        self, url: str, headers: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """GET a URL; return the Response under ``_ok`` or an error envelope.

        Never raises: a tool call reports failure as a value.
        """
        try:
            resp = requests.get(url, headers=headers or {}, timeout=self.timeout)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Request failed: {err}"}

        if resp.status_code == 404:
            detail = "Not found in the ESM Protein Atlas"
            try:
                body = resp.json()
                detail = body.get("detail") or body.get("error") or detail
            except ValueError:
                pass
            return {"status": "error", "error": str(detail)}
        if resp.status_code == 401:
            return {
                "status": "error",
                "error": (
                    "The Atlas rejected the request as unauthorized. Set "
                    f"{API_KEY_NAME} to a Biohub key from {API_KEY_URL}."
                ),
            }
        if resp.status_code >= 400:
            detail = (resp.text or "").strip()[:200]
            return {
                "status": "error",
                "error": f"HTTP {resp.status_code} from the ESM Protein Atlas"
                + (f": {detail}" if detail else ""),
            }
        return {"_ok": resp}

    # ------------------------------------------------------------------
    # identifier resolution
    # ------------------------------------------------------------------

    def _resolve_hash(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Turn whichever identifier was supplied into a ``protein_hash``.

        Returns ``{"hash": ..., "resolved_from": ...}`` or an error envelope.
        ``mgnify_id`` is not resolvable to a hash by any published endpoint and
        is handled on the legacy route instead, so it is not accepted here.
        """
        protein_hash = str(arguments.get("protein_hash") or "").strip().lower()
        if protein_hash:
            if not _HASH_RE.match(protein_hash):
                return {
                    "status": "error",
                    "error": (
                        "protein_hash must be 32 lowercase hex characters (the "
                        "MD5 of the amino-acid sequence)."
                    ),
                }
            return {"hash": protein_hash, "resolved_from": "protein_hash"}

        sequence = _clean_sequence(arguments.get("sequence") or "")
        if sequence:
            return {
                "hash": sequence_hash(sequence),
                "resolved_from": "sequence",
                "sequence": sequence,
            }

        uniprot_id = str(arguments.get("uniprot_id") or "").strip()
        if uniprot_id:
            result = self._get(f"{ATLAS_API}/uniprot/{uniprot_id}")
            if "status" in result:
                return result
            try:
                body = result["_ok"].json()
            except ValueError:
                return {
                    "status": "error",
                    "error": "The UniProt resolver returned a non-JSON body",
                }
            resolved = str(body.get("protein_hash") or "")
            if not resolved:
                return {
                    "status": "error",
                    "error": f"The Atlas has no protein for UniProt {uniprot_id}",
                }
            return {
                "hash": resolved,
                "resolved_from": f"uniprot_id {body.get('accession') or uniprot_id}",
                "sequence": body.get("sequence"),
            }

        return {
            "status": "error",
            "error": (
                "Give one of: mgnify_id (MGYP accession), uniprot_id, sequence, "
                "or protein_hash."
            ),
        }

    # ------------------------------------------------------------------
    # the two routes
    # ------------------------------------------------------------------

    def _fetch_record(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch one public Atlas record, which carries every field we serve."""
        resolved = self._resolve_hash(arguments)
        if "status" in resolved:
            return resolved
        result = self._get(f"{ATLAS_API}/proteins/{resolved['hash']}")
        if "status" in result:
            return result
        try:
            record = result["_ok"].json()
        except ValueError:
            return {"status": "error", "error": "The Atlas returned a non-JSON body"}
        record["_resolved_from"] = resolved["resolved_from"]
        return {"_record": record}

    def _fetch_legacy_mgyp(
        self, mgnify_id: str, as_cif: bool = False
    ) -> Dict[str, Any]:
        """Fetch an MGYP structure from the only route that still accepts one."""
        if not _MGYP_RE.match(mgnify_id):
            return {
                "status": "error",
                "error": (
                    f"'{mgnify_id}' is not an MGnify protein accession. The Atlas "
                    "accepts MGYP followed by exactly twelve digits, for example "
                    "MGYP000911143359."
                ),
            }
        token = get_credential(API_KEY_NAME)
        if not token:
            return {
                "status": "error",
                "error": (
                    "An MGYP accession can only be looked up on the legacy ESM "
                    f"Atlas route, which requires {API_KEY_NAME}. Get a key at "
                    f"{API_KEY_URL}, or identify the protein by uniprot_id, "
                    "sequence or protein_hash, which need no key."
                ),
            }
        suffix = ".cif" if as_cif else ".pdb"
        result = self._get(
            f"{LEGACY_MGYP_STRUCTURE}/{mgnify_id}{suffix}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if "status" in result:
            return result
        return {"_text": result["_ok"].text}

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "get_structure":
            return self._get_structure(arguments)
        if operation == "get_confidence":
            return self._get_confidence(arguments)
        if operation == "get_sequence":
            return self._get_sequence(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _get_structure(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        fmt = (arguments.get("format") or "pdb").strip().lower()
        if fmt not in ("pdb", "mmcif", "cif"):
            return {"status": "error", "error": "format must be 'pdb' or 'mmcif'"}
        want_cif = fmt in ("mmcif", "cif")

        mgnify_id = str(arguments.get("mgnify_id") or "").strip()
        if mgnify_id:
            fetched = self._fetch_legacy_mgyp(mgnify_id, as_cif=want_cif)
            if "status" in fetched:
                return fetched
            out = {
                "status": "success",
                "mgnify_id": mgnify_id,
                "format": "mmcif" if want_cif else "pdb",
                "structure": fetched["_text"],
                "source_api": "legacy MGnify fetch (requires ESM_API_KEY)",
            }
            if want_cif:
                # The Atlas documents its CIF conversion as having known issues
                # and recommends converting the PDB instead. Say so rather than
                # hand back a file that may not parse.
                out["note"] = (
                    "The Atlas documents known issues in this CIF conversion and "
                    "recommends requesting format 'pdb' and converting it. Note "
                    "also that pLDDT is on a 0-100 scale in the CIF B-factor "
                    "column but 0-1 in the PDB one."
                )
            return out

        fetched = self._fetch_record(arguments)
        if "status" in fetched:
            return fetched
        record = fetched["_record"]
        if want_cif:
            return {
                "status": "error",
                "error": (
                    "The public Atlas API serves PDB only. Request format 'pdb', "
                    "or use an mgnify_id, whose legacy route can return CIF."
                ),
            }
        pdb_text = record.get("pdb")
        if not pdb_text:
            return {
                "status": "error",
                "error": (
                    "The Atlas record carries no predicted structure for this protein."
                ),
            }
        return {
            "status": "success",
            "protein_hash": record.get("protein_hash"),
            "resolved_from": record.get("_resolved_from"),
            "accession": record.get("accession"),
            "source": record.get("source"),
            "format": "pdb",
            "structure": pdb_text,
            "folded_on_demand": record.get("folded_on_demand"),
            "source_api": "public ESM Protein Atlas API (no key required)",
        }

    def _get_confidence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.get("include_pae"):
            # Saying nothing here would be the silent failure: the retired API
            # served a PAE matrix and neither replacement does.
            return {
                "status": "error",
                "error": (
                    "The ESM Protein Atlas no longer serves a PAE matrix for a "
                    "stored prediction; neither the public record nor the legacy "
                    "MGnify route includes one. Call with include_pae false for "
                    "pLDDT and pTM, or fold the sequence yourself with a tool "
                    "that returns PAE."
                ),
            }

        mgnify_id = str(arguments.get("mgnify_id") or "").strip()
        if mgnify_id:
            fetched = self._fetch_legacy_mgyp(mgnify_id)
            if "status" in fetched:
                return fetched
            _, plddt = parse_pdb_backbone(fetched["_text"])
            scored = [v for v in plddt if v is not None]
            return {
                "status": "success",
                "data": {
                    "mgnify_id": mgnify_id,
                    "ptm": None,
                    "mean_plddt": (
                        round(sum(scored) / len(scored), 4) if scored else None
                    ),
                    "num_residues": len(plddt),
                    "plddt": plddt,
                    "plddt_scale": "0-1",
                    "plddt_precision": "two decimals",
                    "source_api": "legacy MGnify fetch (requires ESM_API_KEY)",
                    "note": (
                        "pLDDT is read from the B-factor column of the predicted "
                        "structure, which is all the legacy route serves, so it "
                        "carries that column's two decimal places rather than the "
                        "full precision the public route reports; pTM is not in "
                        "the structure at all. Identify the protein by "
                        "uniprot_id, sequence or protein_hash to get both at full "
                        "precision."
                    ),
                },
            }

        fetched = self._fetch_record(arguments)
        if "status" in fetched:
            return fetched
        record = fetched["_record"]
        plddt = record.get("residues_plddt") or []
        return {
            "status": "success",
            "data": {
                "protein_hash": record.get("protein_hash"),
                "resolved_from": record.get("_resolved_from"),
                "ptm": record.get("ptm"),
                "mean_plddt": record.get("mean_plddt"),
                "num_residues": len(plddt),
                "plddt": plddt,
                "plddt_scale": "0-1",
                "source_api": "public ESM Protein Atlas API (no key required)",
            },
        }

    def _get_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        mgnify_id = str(arguments.get("mgnify_id") or "").strip()
        if mgnify_id:
            fetched = self._fetch_legacy_mgyp(mgnify_id)
            if "status" in fetched:
                return fetched
            sequence, _ = parse_pdb_backbone(fetched["_text"])
            return {
                "status": "success",
                "mgnify_id": mgnify_id,
                "sequence": sequence,
                "length": len(sequence),
                "source_api": "legacy MGnify fetch (requires ESM_API_KEY)",
                "note": (
                    "The legacy route serves structure only, so the sequence is "
                    "read from the residue names of the predicted model. A "
                    "residue the PDB names with an unmapped code appears as X."
                ),
            }

        fetched = self._fetch_record(arguments)
        if "status" in fetched:
            return fetched
        record = fetched["_record"]
        sequence = record.get("sequence")
        return {
            "status": "success",
            "protein_hash": record.get("protein_hash"),
            "resolved_from": record.get("_resolved_from"),
            "accession": record.get("accession"),
            "source": record.get("source"),
            "sequence": sequence,
            "length": record.get("sequence_length")
            or (len(sequence) if sequence else 0),
            "source_api": "public ESM Protein Atlas API (no key required)",
        }
