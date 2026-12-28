"""Pep-Calc.com peptide property calculator tool.

Pep-Calc.com (https://pep-calc.com) computes physicochemical properties for
peptides that may carry N-terminal and C-terminal chemical modifications
(e.g. N-terminal acetylation, C-terminal amidation) and non-standard /
peptoid residues. This is the synthetic / therapeutic-peptide case that a
bare-sequence calculator (such as ExPASy ProtParam) cannot model, because the
terminal group changes the molecular formula, monoisotopic / average
molecular weight, isoelectric point (pI), and extinction coefficient.

API: https://api.pep-calc.com
  GET /peptide?seq={SEQ}&N_term={N}&C_term={C}
      -> seqString, seqList, nString, cString, nName, cName, nModified,
         cModified, seqLength, formula, molecularWeight (monoisotopic),
         molecularWeightAverage
  GET /peptide/iso?seq={SEQ}&N_term={N}&C_term={C}   -> {pI}
  GET /peptide/extinction?seq={SEQ}                  -> {oxidized, reduced}

Errors are returned as JSON {message, status, errorCode} with HTTP 400.
No API key required.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool

_TIMEOUT = 30

# Pep-Calc reads a terminal group as a chemical formula, so the names chemists
# write are not what it expects: "Ac" is actinium to it, and ACDW with
# N_term=Ac came back as C21H27AcN6O6S / 718.20 Da instead of the acetylated
# peptide C23H30N6O7S / 534.19 Da. These map the names onto the formulae.
_N_TERM_ALIASES = {
    "ac": "CH3CO",
    "acetyl": "CH3CO",
    "acetylated": "CH3CO",
    "ch3c=o": "CH3CO",
    "me": "CH3",
    "methyl": "CH3",
    "formyl": "HCO",
    "myristoyl": "C13H27CO",
    "palmitoyl": "C15H31CO",
    "free amine": "H",
    "unmodified": "H",
}
_C_TERM_ALIASES = {
    "amide": "NH2",
    "amidated": "NH2",
    "conh2": "NH2",
    "acid": "OH",
    "free acid": "OH",
    "unmodified": "OH",
}
# The groups that mean "this terminus is not modified"; Pep-Calc names them
# "Unmodified" rather than leaving the name null.
_UNMODIFIED = {"n": {"H"}, "c": {"OH"}}


_ORGANIC = {"H", "B", "C", "N", "O", "F", "Si", "P", "S", "Cl", "Se", "Br", "I"}


def _elements_of_no_organic_group(formula: str) -> List[str]:
    """Elements that say a name was read as chemistry; a salt (ONa) is allowed."""
    formula = re.sub(r"O(Na|K|Li)(?![a-z])", "O", formula)
    return [e for e in re.findall(r"[A-Z][a-z]?", formula) if e not in _ORGANIC]


def _resolve_group(group: str, aliases: Dict[str, str]):
    """Return (formula, note) for a terminal group, translating known names."""
    resolved = aliases.get(group.strip().lower())
    if resolved is None or resolved == group:
        return group, None
    return resolved, f"{group} -> {resolved}"


@register_tool("PepCalcTool")
class PepCalcTool(BaseTool):
    """Terminal-modification-aware peptide physicochemical properties."""

    BASE_URL = "https://api.pep-calc.com"

    # Fields copied verbatim from the /peptide endpoint into the output record.
    _CORE_FIELDS = (
        "seqString",
        "seqList",
        "seqLength",
        "nString",
        "cString",
        "nName",
        "cName",
        "nModified",
        "cModified",
        "formula",
        "molecularWeight",
        "molecularWeightAverage",
    )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        seq = (arguments.get("seq") or arguments.get("sequence") or "").strip()
        if not seq:
            return {"status": "error", "error": "seq is required"}

        # N_term / C_term are the chemical group strings Pep-Calc expects.
        # Defaults match an unmodified peptide: free amine (H) and free acid (OH).
        n_term = str(arguments.get("N_term", "H")).strip() or "H"
        c_term = str(arguments.get("C_term", "OH")).strip() or "OH"

        # Pep-Calc parses the terminal group as chemistry, so a group name is
        # not a group formula: "Ac" is the element actinium, not an acetyl.
        # Translate the names people write for the common groups into the
        # formulae Pep-Calc means by them.
        n_term, n_alias = _resolve_group(n_term, _N_TERM_ALIASES)
        c_term, c_alias = _resolve_group(c_term, _C_TERM_ALIASES)

        params = {"seq": seq, "N_term": n_term, "C_term": c_term}

        # Core properties (formula, MW, modification flags) — required.
        core = self._get_json("/peptide", params)
        if core.get("status") == "error":
            return core
        core_data = core["data"]

        # isoelectric point — best effort (do not fail the whole call if absent).
        iso_data = self._get_json("/peptide/iso", params)
        pi_value = None
        if iso_data.get("status") == "success":
            pi_value = iso_data["data"].get("pI")

        # extinction coefficient — only needs the sequence.
        ext = self._get_json("/peptide/extinction", {"seq": seq})
        ext_value = ext["data"] if ext.get("status") == "success" else None

        # Pep-Calc knows a name for a few groups only (nName "Acetyl") and adds up
        # the atoms of any other formula, which is right for CH3CH2CO and wrong
        # for a name that happens to be an element, such as Ac.
        by_atoms = []
        for side, label, group in (("n", "N_term", n_term), ("c", "C_term", c_term)):
            if group in _UNMODIFIED[side] or core_data.get(f"{side}Name") is not None:
                continue
            metals = _elements_of_no_organic_group(group)
            if metals:
                return {
                    "status": "error",
                    "error": (
                        f"Pep-Calc read {label}='{group}' as the element "
                        f"{', '.join(metals)}, giving the formula "
                        f"{core_data.get('formula')!r}, which is another molecule. "
                        "Give the group's formula, e.g. 'CH3CO' for N-terminal "
                        "acetyl or 'NH2' for C-terminal amide."
                    ),
                }
            by_atoms.append(f"{label}='{group}'")

        data = {field: core_data.get(field) for field in self._CORE_FIELDS}
        data["isoelectricPoint"] = pi_value
        data["extinctionCoefficient"] = ext_value

        # Null because the request failed, not because there is no value.
        missing = {
            field: answer.get("error")
            for field, answer in (
                ("isoelectricPoint", iso_data),
                ("extinctionCoefficient", ext),
            )
            if answer.get("status") != "success"
        }
        aliases = {k: v for k, v in (("N_term", n_alias), ("C_term", c_alias)) if v}
        return {
            "status": "success",
            "data": data,
            "metadata": {
                **({"not_answered": missing} if missing else {}),
                **({"group_names_resolved": aliases} if aliases else {}),
                **(
                    {
                        "note": f"Pep-Calc has no name for {' and '.join(by_atoms)} "
                        "and counted its atoms as a formula; check that it is one."
                    }
                    if by_atoms
                    else {}
                ),
                "source": "Pep-Calc.com",
                "endpoint": f"{self.BASE_URL}/peptide",
                "N_term": n_term,
                "C_term": c_term,
                "molecular_weight_units": "Da (monoisotopic)",
                "molecular_weight_average_units": "Da (average)",
            },
        }

    def _get_json(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.BASE_URL}{path}"
        try:
            resp = request_with_retry(
                requests, "GET", url, params=params, timeout=_TIMEOUT
            )
        except Exception as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}

        try:
            payload = resp.json()
        except Exception:
            return {
                "status": "error",
                "error": "Failed to parse JSON response",
                "detail": resp.text[:500],
            }

        # Pep-Calc signals errors with a JSON {message, status, errorCode} body.
        if isinstance(payload, dict) and "errorCode" in payload:
            return {
                "status": "error",
                "error": payload.get("message", "Pep-Calc API error"),
                "errorCode": payload.get("errorCode"),
            }

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"HTTP {resp.status_code}",
                "detail": resp.text[:500],
            }

        return {"status": "success", "data": payload}
