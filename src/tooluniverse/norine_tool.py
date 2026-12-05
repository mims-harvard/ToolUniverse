"""Norine non-ribosomal peptide (NRP) lookup tool (live REST, keyless).

Norine (https://bioinfo.cristal.univ-lille.fr/norine/, Bonsai Bioinformatics,
Universite de Lille) is the reference knowledgebase for non-ribosomal peptides
(NRPs): bacterial/fungal secondary-metabolite peptides assembled by NRP
synthetases rather than the ribosome. These molecules (e.g. tyrocidine,
microcystin, surfactin) frequently contain non-proteinogenic monomers
(D-amino acids, Orn, ornithine, fatty-acid tails) and are cyclic or branched,
so they are NOT covered by ribosomal / therapeutic / MHC peptide resources.

``NorineGetPeptideTool`` (Norine_get_peptide) looks a record up either by
peptide name (GET /norine/rest/name/json/{name}) or by Norine ID
(GET /norine/rest/id/json/{id}, zero-padded to 5 digits). The two routes wrap
their results differently (name route: top-level ``peptides`` list; id route:
``norine.peptide`` list); this tool normalizes both into a single ``peptides``
list and surfaces the count plus first-record general/structure fields.

The public REST API is keyless. The explicit ``/json/`` path segment is
required to get ``application/json`` (the default routes return HTML).
"""

import os
import tempfile
from typing import Any, Dict, List, Optional

import requests
from requests import certs as _requests_certs

from .base_tool import BaseTool
from .tool_registry import register_tool

_BASE_URL = "https://bioinfo.cristal.univ-lille.fr/norine/rest"
_TIMEOUT = 30
# The server's nginx rejects the default python-requests User-Agent with 403;
# a browser-like User-Agent is required.
_HEADERS = {
    "Accept": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
}

# The Norine host serves a valid certificate (issued by GEANT TLS ECC 1) but
# omits that intermediate from the TLS handshake, so default verification fails
# with "unable to get local issuer certificate". Ship the intermediate and
# verify the full chain against it rather than disabling verification.
_GEANT_TLS_ECC_1_PEM = """-----BEGIN CERTIFICATE-----
MIIDNzCCArygAwIBAgIQQv3c4SYWB+Gl5pNaQAFh3TAKBggqhkjOPQQDAzBsMQsw
CQYDVQQGEwJHUjE3MDUGA1UECgwuSGVsbGVuaWMgQWNhZGVtaWMgYW5kIFJlc2Vh
cmNoIEluc3RpdHV0aW9ucyBDQTEkMCIGA1UEAwwbSEFSSUNBIFRMUyBFQ0MgUm9v
dCBDQSAyMDIxMB4XDTI1MDEwMzExMTQyMVoXDTM5MTIzMTExMTQyMFowYDELMAkG
A1UEBhMCR1IxNzA1BgNVBAoMLkhlbGxlbmljIEFjYWRlbWljIGFuZCBSZXNlYXJj
aCBJbnN0aXR1dGlvbnMgQ0ExGDAWBgNVBAMMD0dFQU5UIFRMUyBFQ0MgMTB2MBAG
ByqGSM49AgEGBSuBBAAiA2IABANPWLwh0Za2UqtbLV7/qNRm78zsttgSuvhn73bU
GtxETsVOEZeMUfMjgHw8EwrsSJI9oj0CgZQFFSEY1NJfcxA/NJiOYJUKPsFbpOrY
dr0q4g+aBZsXWeh7bMCzx24g/aOCAS0wggEpMBIGA1UdEwEB/wQIMAYBAf8CAQAw
HwYDVR0jBBgwFoAUyRtTgRL+BNUW0aq8mm+3oJUZbsowTQYIKwYBBQUHAQEEQTA/
MD0GCCsGAQUFBzAChjFodHRwOi8vY3J0LmhhcmljYS5nci9IQVJJQ0EtVExTLVJv
b3QtMjAyMS1FQ0MuY2VyMBEGA1UdIAQKMAgwBgYEVR0gADAdBgNVHSUEFjAUBggr
BgEFBQcDAgYIKwYBBQUHAwEwQgYDVR0fBDswOTA3oDWgM4YxaHR0cDovL2NybC5o
YXJpY2EuZ3IvSEFSSUNBLVRMUy1Sb290LTIwMjEtRUNDLmNybDAdBgNVHQ4EFgQU
6ZkGjRcfq/uWGlrIW15dXuzanI8wDgYDVR0PAQH/BAQDAgGGMAoGCCqGSM49BAMD
A2kAMGYCMQD2M1caaY2OwmthgmANUQg3LBLI0/2LiCdxa2zNq0G59wVzbjEk0cR/
px52OegIwRACMQCk+iTmBlR6Xfv6igiiaFiPYfN2HfbcYLWbot5DZ2H1b4JVJV+V
rga7uu50SDG9hf4=
-----END CERTIFICATE-----
"""

_CA_BUNDLE_PATH: Optional[str] = None


def _ca_bundle() -> str:
    """Path to the standard CA roots plus the GEANT intermediate Norine omits.

    Uses ``requests.certs.where()`` for the root bundle rather than importing
    certifi directly: requests (a declared dependency) re-exports the same
    bundle path, so this keeps full TLS validation without relying on an
    undeclared transitive import of certifi.
    """
    global _CA_BUNDLE_PATH
    if _CA_BUNDLE_PATH and os.path.exists(_CA_BUNDLE_PATH):
        return _CA_BUNDLE_PATH
    fd, path = tempfile.mkstemp(prefix="norine_ca_", suffix=".pem")
    with os.fdopen(fd, "w") as fh:
        with open(_requests_certs.where()) as roots:
            fh.write(roots.read())
        fh.write("\n")
        fh.write(_GEANT_TLS_ECC_1_PEM)
    _CA_BUNDLE_PATH = path
    return path


def _err(message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": "error", "error": message}
    out.update(extra)
    return out


def _normalize_id(raw: Any) -> Optional[str]:
    """Coerce a Norine id to a zero-padded 5-digit string.

    Accepts 123, '123', '00123', 'NOR00123' -> '00123'. Returns None if no
    digits are present.
    """
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if not digits:
        return None
    # Strip leading zeros then re-pad so 'NOR00123' and 123 both -> '00123'.
    digits = digits.lstrip("0") or "0"
    return digits.zfill(5)


def _extract_peptides(payload: Any) -> Optional[List[Any]]:
    """Normalize name-route ('peptides') vs id-route ('norine.peptide')
    wrapping into one flat list. Returns None if the shape is unrecognized.
    """
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("peptides"), list):
        return payload["peptides"]
    norine = payload.get("norine")
    if isinstance(norine, dict) and isinstance(norine.get("peptide"), list):
        return norine["peptide"]
    return None


def _first_record_summary(peptides: List[Any]) -> Dict[str, Any]:
    """Surface general/structure fields of the first record for metadata."""
    if not peptides or not isinstance(peptides[0], dict):
        return {}
    first = peptides[0]
    general = first.get("general")
    structure = first.get("structure")
    if not isinstance(general, dict):
        general = {}
    if not isinstance(structure, dict):
        structure = {}
    return {
        "id": general.get("id"),
        "name": general.get("name"),
        "family": general.get("family"),
        "category": general.get("category"),
        "formula": general.get("formula"),
        "mw": general.get("mw"),
        "activity": general.get("activity"),
        "structure_type": structure.get("type"),
        "structure_size": structure.get("size"),
        "composition": structure.get("composition"),
    }


@register_tool(
    "NorineGetPeptideTool",
    config={
        "name": "Norine_get_peptide",
        "type": "NorineGetPeptideTool",
        "description": (
            "Programmatic keyless lookup of non-ribosomal peptide (NRP) records "
            "from Norine (Nonribosomal Peptides Database, Universite de Lille) "
            "by peptide name or Norine ID. Returns the curated structure "
            "(monomer composition, cyclic/linear type, monomer graph), "
            "molecular formula/weight, SMILES, biological activity, source "
            "organism (taxId), and literature references (PMIDs). NRPs are "
            "bacterial/fungal peptides made by NRP synthetases (not the "
            "ribosome) and often contain non-proteinogenic monomers and "
            "cyclic/branched backbones (e.g. tyrocidine, microcystin, "
            "surfactin), so they are NOT covered by ribosomal/therapeutic/MHC "
            "peptide resources. Provide 'name' (e.g. 'tyrocidine' -> 4 records) "
            "OR 'norine_id' (e.g. '00123', zero-padded to 5 digits). The name "
            "route may return several peptides of a family; the id route "
            "returns one. Keyless Norine REST API."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "name": {
                    "type": ["string", "null"],
                    "description": (
                        "Peptide (or family) name to look up. Example: "
                        "'tyrocidine' returns 4 records (tyrocidine A-D). "
                        "Case-insensitive partial-family matching is handled by "
                        "Norine. Provide either 'name' or 'norine_id', not both."
                    ),
                },
                "norine_id": {
                    "type": ["string", "integer", "null"],
                    "description": (
                        "Norine peptide ID. Accepts a bare number, a "
                        "zero-padded 5-digit string, or a 'NOR00123'-style ID "
                        "(digits are extracted and zero-padded to 5 digits). "
                        "Example: '00123' (microcystin family, category PK-NRP, "
                        "organism Anabaena, taxId 1163). Provide either 'name' "
                        "or 'norine_id', not both."
                    ),
                },
            },
            "required": [],
        },
        "return_schema": {
            "oneOf": [
                {
                    "type": "object",
                    "description": "Successful Norine peptide lookup.",
                    "properties": {
                        "status": {"type": "string", "enum": ["success"]},
                        "data": {
                            "type": "object",
                            "properties": {
                                "peptides": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "cite": {"type": "array"},
                                            "general": {
                                                "type": "object",
                                                "properties": {
                                                    "id": {"type": "string"},
                                                    "name": {"type": "string"},
                                                    "family": {"type": "string"},
                                                    "syno": {"type": "array"},
                                                    "category": {"type": "string"},
                                                    "formula": {"type": "string"},
                                                    "mw": {
                                                        "type": ["string", "number"]
                                                    },
                                                    "comment": {"type": "string"},
                                                    "status": {"type": "string"},
                                                    "activity": {"type": "array"},
                                                    "source": {"type": "string"},
                                                    "doi": {"type": "string"},
                                                },
                                            },
                                            "structure": {
                                                "type": "object",
                                                "properties": {
                                                    "type": {"type": "string"},
                                                    "size": {
                                                        "type": ["integer", "string"]
                                                    },
                                                    "composition": {"type": "string"},
                                                    "graph": {"type": "string"},
                                                    "smiles": {"type": "string"},
                                                },
                                            },
                                            "organism": {"type": "array"},
                                            "reference": {"type": "array"},
                                        },
                                    },
                                    "description": (
                                        "Normalized list of Norine NRP records "
                                        "(name route 'peptides' and id route "
                                        "'norine.peptide' merged here)."
                                    ),
                                }
                            },
                            "required": ["peptides"],
                        },
                        "metadata": {
                            "type": "object",
                            "properties": {
                                "source": {"type": "string"},
                                "url": {"type": "string"},
                                "lookup_mode": {"type": "string"},
                                "query": {"type": "string"},
                                "count": {"type": "integer"},
                                "first_record": {"type": "object"},
                            },
                        },
                    },
                    "required": ["status", "data", "metadata"],
                },
                {
                    "type": "object",
                    "description": "Error result.",
                    "properties": {
                        "status": {"type": "string", "enum": ["error"]},
                        "error": {"type": "string"},
                        "url": {"type": "string"},
                        "response_snippet": {"type": "string"},
                    },
                    "required": ["status", "error"],
                },
            ]
        },
        "test_examples": [
            {"name": "tyrocidine"},
            {"norine_id": "00123"},
        ],
        "label": [
            "Norine",
            "Non-ribosomal Peptide",
            "NRP",
            "Cyclic Peptide",
            "Peptide",
        ],
        "metadata": {
            "tags": [
                "Norine",
                "non-ribosomal peptide",
                "NRP",
                "cyclic peptide",
                "monomer",
                "SMILES",
                "peptide",
            ],
            "estimated_execution_time": "1-10 seconds",
        },
    },
)
class NorineGetPeptideTool(BaseTool):
    """Look up a Norine NRP record by peptide name or Norine ID."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}

        name = arguments.get("name")
        if isinstance(name, str):
            name = name.strip() or None

        raw_id = arguments.get("norine_id")
        if isinstance(raw_id, str):
            raw_id = raw_id.strip() or None

        has_name = name is not None
        has_id = raw_id is not None

        if has_name and has_id:
            return _err("Provide either 'name' or 'norine_id', not both.")
        if not has_name and not has_id:
            return _err("One of 'name' or 'norine_id' is required.")

        if has_id:
            norine_id = _normalize_id(raw_id)
            if norine_id is None:
                return _err(f"Invalid norine_id: {raw_id!r} (no numeric ID found).")
            lookup_mode = "id"
            query = norine_id
            url = f"{_BASE_URL}/id/json/{norine_id}"
        else:
            lookup_mode = "name"
            query = name
            url = f"{_BASE_URL}/name/json/{requests.utils.quote(name, safe='')}"

        try:
            resp = requests.get(
                url, headers=_HEADERS, timeout=_TIMEOUT, verify=_ca_bundle()
            )
        except requests.exceptions.RequestException as exc:
            return _err(f"Request to Norine failed: {exc}", url=url)

        if resp.status_code == 404:
            return _err(f"No Norine record found ({lookup_mode}={query}).", url=url)
        if resp.status_code != 200:
            return _err(
                f"Norine returned HTTP {resp.status_code}",
                url=url,
                response_snippet=(resp.text or "")[:200],
            )

        try:
            payload = resp.json()
        except ValueError:
            return _err(
                "Norine returned a non-JSON response (ensure the /json/ route "
                "is used; default routes return HTML).",
                url=url,
                response_snippet=(resp.text or "")[:200],
            )

        peptides = _extract_peptides(payload)
        if peptides is None:
            return _err(
                "Unexpected Norine response shape (no 'peptides' or "
                "'norine.peptide' list found).",
                url=url,
                response_snippet=(resp.text or "")[:200],
            )

        # Both routes return HTTP 200 with an empty list when nothing matches.
        if not peptides:
            return _err(f"No Norine peptide found ({lookup_mode}={query}).", url=url)

        return {
            "status": "success",
            "data": {"peptides": peptides},
            "metadata": {
                "source": "Norine (Nonribosomal Peptides Database, "
                "Universite de Lille)",
                "url": url,
                "lookup_mode": lookup_mode,
                "query": str(query),
                "count": len(peptides),
                "first_record": _first_record_summary(peptides),
            },
        }
