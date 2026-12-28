"""
OPSIN tool for ToolUniverse — deterministic IUPAC chemical name -> structure.

OPSIN (Open Parser for Systematic IUPAC Nomenclature) is a grammar-based parser
that converts systematic chemical names into structures (SMILES / InChI / InChIKey).
Unlike a name-lookup service (e.g. NCI/CADD Cactus, which matches names against a
database), OPSIN parses the name itself, so it resolves novel systematic names that
are not present in any database.

API: https://www.ebi.ac.uk/opsin/ws/{name}.json  (EBI-hosted, public, no auth, MIT-licensed)
It answers with one of three statuses:
- "SUCCESS" (HTTP 200): the name parsed cleanly; the body carries
  {"smiles", "inchi", "stdinchi", "stdinchikey", "cml"}.
- "WARNING" (HTTP 200): the name parsed and the body carries the same structure
  fields, plus {"message", "warnings"} saying what OPSIN had to decide for itself
  -- most often APPEARS_AMBIGUOUS, e.g. "dichloroethane", which OPSIN reads as
  ClC(C)Cl. The structure is real; the warning says it is one reading of the name.
- "FAILURE" (HTTP 404): the name is not parseable; the body carries {"message"}.
"""

from typing import Any, Dict
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

OPSIN_BASE = "https://www.ebi.ac.uk/opsin/ws"


@register_tool("OPSINNameToStructureTool")
class OPSINNameToStructureTool(BaseTool):
    """Convert a systematic (IUPAC) chemical name to a chemical structure."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        name = (arguments.get("name") or "").strip()
        if not name:
            return {"status": "error", "error": "'name' parameter is required"}

        url = f"{OPSIN_BASE}/{quote(name, safe='')}.json"
        try:
            resp = requests.get(
                url, headers={"Accept": "application/json"}, timeout=self.timeout
            )
            # OPSIN returns HTTP 404 (with a JSON body) for names it cannot parse;
            # treat that as a structured "not parseable" result, not a hard error.
            if resp.status_code not in (200, 404):
                resp.raise_for_status()
            payload = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"OPSIN request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"OPSIN request failed: {e}"}
        except ValueError:
            return {"status": "error", "error": "OPSIN returned a non-JSON response"}

        # OPSIN has three statuses, and WARNING is a parse: it means OPSIN
        # resolved the name but had to make a call the name left open (usually
        # APPEARS_AMBIGUOUS). Reading only SUCCESS threw away a structure the
        # service had already produced and told the caller the name was not
        # parseable, so the warning is carried through instead.
        status = (payload.get("status") or "").upper()
        if status not in ("SUCCESS", "WARNING"):
            return {
                "status": "success",
                "data": {
                    "name": name,
                    "parsed": False,
                    "smiles": None,
                    "inchi": None,
                    "inchikey": None,
                },
                "metadata": {
                    "parsed": False,
                    "note": payload.get("message")
                    or f"OPSIN could not parse the name '{name}'. "
                    "It must be a systematic/IUPAC name, not a trade or trivial name.",
                    "source": "OPSIN (EBI)",
                },
            }

        data = {
            "name": name,
            "parsed": True,
            "smiles": payload.get("smiles"),
            "inchi": payload.get("stdinchi") or payload.get("inchi"),
            "inchikey": payload.get("stdinchikey"),
        }
        metadata = {"parsed": True, "source": "OPSIN (EBI)"}
        if status == "WARNING":
            warnings = [w for w in payload.get("warnings") or [] if isinstance(w, str)]
            message = payload.get("message")
            if warnings:
                data["warnings"] = warnings
                metadata["warnings"] = warnings
            if message:
                metadata["note"] = message
        return {"status": "success", "data": data, "metadata": metadata}
