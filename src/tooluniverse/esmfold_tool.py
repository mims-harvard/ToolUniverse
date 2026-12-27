"""ESMFold protein structure prediction tool.

Returns an ESMFold prediction for an amino-acid sequence: the PDB coordinate
text plus per-residue pLDDT confidence scores and summary statistics.

Where the prediction comes from
-------------------------------
The keyless ``api.esmatlas.com/foldSequence/v1/pdb/`` this tool used was
retired and answers ``410 Gone`` for every caller. Its own 410 body names
``https://biohub.ai/api/v1/fold`` as the replacement, which requires a Biohub
key.

Rather than turn a keyless tool into a keyed one outright, this tool first asks
the **public** ESM Protein Atlas whether the exact sequence has already been
folded. The Atlas identifies a protein by the MD5 of its sequence, so that is
one keyless request, and a hit returns a real ESMFold prediction with the same
per-residue pLDDT in the B-factor column that this tool has always parsed. Only
a sequence the Atlas has never seen needs folding, and only that case needs a
key.

Max sequence length ~400 aa for fast results.
"""

import hashlib
import re
import urllib.request
from typing import Any, Dict

from tooluniverse.tool_registry import register_tool

# The public Atlas lookup: no key, no account.
ATLAS_PROTEIN_URL = "https://biohub.ai/esm/protein/api/v1alpha1/proteins/{hash}"
# The replacement folding endpoint, named by the retired API's own 410 body.
BIOHUB_FOLD_URL = "https://biohub.ai/api/v1/fold"
BIOHUB_KEY_URL = "https://biohub.ai/api-access/api-keys"


def _clean_sequence(raw: str) -> str:
    """Clean a protein sequence: remove FASTA headers, whitespace, numbers."""
    lines = raw.strip().splitlines()
    cleaned = []
    for line in lines:
        line = line.strip()
        if line.startswith(">"):
            continue
        cleaned.append(line)
    seq = "".join(cleaned).upper()
    return "".join(ch for ch in seq if ch.isalpha())


def _parse_pdb_plddt(pdb_text: str) -> Dict[str, Any]:
    """Parse PDB text to extract per-residue pLDDT from B-factor column."""
    residue_plddt = {}
    for line in pdb_text.splitlines():
        if not line.startswith("ATOM"):
            continue
        atom_name = line[12:16].strip()
        if atom_name != "CA":
            continue
        res_name = line[17:20].strip()
        res_num = int(line[22:26].strip())
        plddt = float(line[60:66].strip())
        residue_plddt[res_num] = {"residue": res_name, "plddt": round(plddt, 2)}

    if not residue_plddt:
        return {"residues": [], "mean_plddt": 0.0, "length": 0}

    plddt_values = [v["plddt"] for v in residue_plddt.values()]
    mean_plddt = round(sum(plddt_values) / len(plddt_values), 2)

    confident = sum(1 for v in plddt_values if v >= 0.70)
    very_confident = sum(1 for v in plddt_values if v >= 0.90)
    low_confidence = sum(1 for v in plddt_values if v < 0.50)

    residues = []
    for num in sorted(residue_plddt.keys()):
        entry = residue_plddt[num]
        residues.append(
            {
                "position": num,
                "residue": entry["residue"],
                "plddt": entry["plddt"],
            }
        )

    return {
        "residues": residues,
        "mean_plddt": mean_plddt,
        "length": len(residue_plddt),
        "confident_residues": confident,
        "very_confident_residues": very_confident,
        "low_confidence_residues": low_confidence,
        "confident_fraction": round(confident / len(residue_plddt), 3),
    }


@register_tool(
    "ESMFoldTool",
    config={
        "name": "ESMFold_predict_structure",
        "type": "ESMFoldTool",
        "description": (
            "Get an ESMFold predicted 3D structure for an amino acid sequence. "
            "Returns the PDB coordinate text, per-residue pLDDT confidence "
            "(0-1 scale, higher=better) and summary statistics. It answers from "
            "the public ESM Protein Atlas, which holds ESMFold predictions for "
            "hundreds of millions of sequences and needs no key or account, "
            "matching on the exact sequence. It does NOT fold a sequence the "
            "Atlas has never seen: the keyless folding endpoint this tool used "
            "was retired, and the error for a miss names the routes that still "
            "fold (Biohub with ESM_API_KEY, NvidiaNIM_esmfold with "
            "NVIDIA_API_KEY, or the self-hosted esmfold2 provider). Best for "
            "sequences under 400 residues."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "sequence": {
                    "type": "string",
                    "description": (
                        "Protein amino acid sequence in single-letter code. "
                        "Example: 'MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH'. "
                        "FASTA headers and whitespace are stripped. Max ~400 residues "
                        "recommended for fast results."
                    ),
                },
            },
            "required": ["sequence"],
        },
    },
)
class ESMFoldTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        raw_seq = arguments.get("sequence", "")
        if not raw_seq:
            return {"status": "error", "error": "sequence is required"}

        seq = _clean_sequence(raw_seq)

        valid_aa = set("ACDEFGHIKLMNPQRSTVWY")
        invalid = set(seq) - valid_aa
        if invalid:
            return {
                "status": "error",
                "error": "Invalid amino acid characters: {}. Use standard single-letter codes.".format(
                    ", ".join(sorted(invalid))
                ),
            }

        if len(seq) < 10:
            return {
                "status": "error",
                "error": "Sequence must be at least 10 amino acids long",
            }

        if len(seq) > 800:
            return {
                "status": "error",
                "error": "Sequence too long ({} aa). ESMFold works best under 400 residues, max 800.".format(
                    len(seq)
                ),
            }

        protein_hash = hashlib.md5(seq.encode()).hexdigest()
        stored = self._stored_atlas_prediction(protein_hash)
        if "error" in stored:
            return stored
        pdb_text = stored.get("pdb_text")

        if not pdb_text:
            # Nothing stored, so the sequence has to be folded, and every route
            # that still folds needs credentials of some kind. Say which.
            return {
                "status": "error",
                "error": (
                    "This sequence is not in the public ESM Protein Atlas, so it "
                    "has to be folded, and the keyless endpoint this tool used "
                    "(api.esmatlas.com/foldSequence) was retired and answers 410 "
                    "Gone. Routes that still fold a new sequence: "
                    f"{BIOHUB_FOLD_URL} with a Biohub key from {BIOHUB_KEY_URL} "
                    "(set ESM_API_KEY); NvidiaNIM_esmfold with NVIDIA_API_KEY; or "
                    "the self-hosted esmfold2 remote provider in this package. "
                    "A sequence the Atlas already holds still needs no key: pass "
                    "it to ESMAtlas_get_structure."
                ),
                "sequence_length": len(seq),
                "protein_hash": protein_hash,
            }

        if "ATOM" not in pdb_text:
            return {
                "status": "error",
                "error": "The Atlas returned a structure with no ATOM records",
            }

        metrics = _parse_pdb_plddt(pdb_text)

        return {
            "status": "success",
            "data": {
                "sequence_length": len(seq),
                "mean_plddt": metrics["mean_plddt"],
                "confident_residues": metrics["confident_residues"],
                "very_confident_residues": metrics["very_confident_residues"],
                "low_confidence_residues": metrics["low_confidence_residues"],
                "confident_fraction": metrics["confident_fraction"],
                "per_residue_plddt": metrics["residues"],
                "pdb_text": pdb_text,
                "protein_hash": protein_hash,
                "source": (
                    "stored ESMFold prediction from the public ESM Protein Atlas "
                    "(no key required); not folded on this call"
                ),
            },
        }

    @staticmethod
    def _stored_atlas_prediction(protein_hash: str) -> Dict[str, Any]:
        """Ask the public Atlas for a stored prediction of this exact sequence.

        Returns ``{"pdb_text": ...}`` on a hit, ``{"pdb_text": None}`` when the
        Atlas does not hold the sequence, or an error envelope for anything
        else. A miss is not an error here: the caller turns it into advice.
        """
        import json

        url = ATLAS_PROTEIN_URL.format(hash=protein_hash)
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"pdb_text": None}
            return {
                "status": "error",
                "error": "The ESM Protein Atlas returned HTTP {}: {}".format(
                    e.code, e.reason
                ),
            }
        except urllib.error.URLError as e:
            return {
                "status": "error",
                "error": "Failed to reach the ESM Protein Atlas: {}".format(
                    str(e.reason)
                ),
            }
        except ValueError:
            return {
                "status": "error",
                "error": "The ESM Protein Atlas returned a non-JSON body",
            }
        return {"pdb_text": body.get("pdb")}
