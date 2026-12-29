"""NCI CACTUS Chemical Identifier Resolver tool for ToolUniverse.

The NCI Computer-Aided Chemistry (CACTUS) Chemical Identifier Resolver
is a free public service from the National Cancer Institute that converts
between chemical identifiers: names, SMILES, InChI, InChIKey, CAS numbers,
molecular formula, molecular weight, and more.

API: https://cactus.nci.nih.gov/chemical/structure/
No authentication required. Free public access.

An identifier the resolver does not recognize is answered with HTTP 500 and an
HTML "Page not found (404)" body, not with 404, so the body has to be read to
tell an unknown identifier from a server that is down. resolve_all makes one
such request per representation, so it reads the same body per request: a null
field is "the resolver has no value" only when the resolver answered, and
metadata.incomplete / metadata.failed_representations say when it did not.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

CACTUS_BASE_URL = "https://cactus.nci.nih.gov/chemical/structure"

#: CACTUS never answers 404 for an identifier it cannot resolve. It answers
#: HTTP 500 and puts Django's own 404 page in the body:
#: ``<h1>Page not found (404)</h1>``. The status alone cannot tell that apart
#: from a real outage, so the body is what decides.
NOT_FOUND_PAGE = "page not found (404)"

VALID_REPRESENTATIONS = (
    "smiles",
    "iupac_name",
    "formula",
    "cas",
    "stdinchi",
    "stdinchikey",
    "mw",
    "names",
    "sdf",
    "inchi",
    "inchikey",
)


@register_tool("NCICACTUSTool")
class NCICACTUSTool(BaseTool):
    """
    Convert chemical identifiers using the NCI CACTUS resolver.

    Accepts chemical names, SMILES, InChI, InChIKey, or CAS numbers as input
    and returns the requested representation (SMILES, IUPAC name, InChI,
    InChIKey, molecular formula, molecular weight, CAS number, or synonyms).
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        identifier = (arguments.get("identifier") or "").strip()
        representation = (arguments.get("representation") or "smiles").strip().lower()
        resolve_all = bool(arguments.get("resolve_all", False))

        if not identifier:
            return {
                "status": "error",
                "error": "identifier is required",
                "retryable": False,
            }

        if representation not in VALID_REPRESENTATIONS:
            return {
                "status": "error",
                "error": f"representation must be one of: {', '.join(VALID_REPRESENTATIONS)}",
                "retryable": False,
            }

        if resolve_all:
            return self._resolve_multiple(identifier)

        return self._resolve_single(identifier, representation)

    @staticmethod
    def _identifier_not_recognized(resp: requests.Response) -> bool:
        """Whether a failed answer is the resolver's own "not found" page.

        An identifier CACTUS does not recognize comes back as HTTP 500 carrying
        ``<h1>Page not found (404)</h1>``, so reading the status alone reported
        "NCI CACTUS HTTP 500" for a name that simply does not exist. A 5xx
        without that page is a real outage and stays an error, which is why the
        body, not the status, is what this reads.
        """
        if resp.status_code == 404:
            return True
        try:
            body = resp.text or ""
        except Exception:
            return False
        return NOT_FOUND_PAGE in body[:500].lower()

    def _resolve_single(self, identifier: str, representation: str) -> Dict[str, Any]:
        url = f"{CACTUS_BASE_URL}/{requests.utils.quote(identifier)}/{representation}"
        try:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code != 200 and self._identifier_not_recognized(resp):
                return {
                    "status": "error",
                    "error": f"Could not resolve '{identifier}' — identifier not recognized",
                    "retryable": False,
                }
            resp.raise_for_status()
            text = resp.text.strip()
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            value = lines if len(lines) > 1 else (lines[0] if lines else "")
            return {
                "status": "success",
                "data": {
                    "identifier": identifier,
                    "representation": representation,
                    "result": value,
                },
                "metadata": {"source": "NCI CACTUS Chemical Identifier Resolver"},
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "NCI CACTUS request timed out",
                "retryable": True,
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to NCI CACTUS",
                "retryable": True,
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"NCI CACTUS HTTP {code}",
                # A 500 that reaches here is not an unknown identifier -- that
                # case is answered above from the body -- so it is the service
                # itself failing, and worth trying again.
                "retryable": code in (429, 500, 502, 503, 504),
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"NCI CACTUS error: {e}",
                "retryable": False,
            }

    def _resolve_multiple(self, identifier: str) -> Dict[str, Any]:
        targets: List[str] = [
            "smiles",
            "iupac_name",
            "formula",
            "mw",
            "stdinchikey",
            "cas",
        ]
        results: Dict[str, Any] = {}
        # resolve_all makes six requests, and a field that came back empty
        # because one of them failed is not the same as one the resolver has no
        # value for. Reading only "is it None" made every outage look like an
        # unrecognized identifier, and a part-failed answer look complete.
        service_errors: List[str] = []
        for rep in targets:
            url = f"{CACTUS_BASE_URL}/{requests.utils.quote(identifier)}/{rep}"
            try:
                resp = requests.get(url, timeout=self.timeout)
                if resp.status_code == 200:
                    lines = [
                        ln.strip()
                        for ln in resp.text.strip().splitlines()
                        if ln.strip()
                    ]
                    results[rep] = (
                        lines if len(lines) > 1 else (lines[0] if lines else None)
                    )
                else:
                    results[rep] = None
                    if not self._identifier_not_recognized(resp):
                        service_errors.append(f"{rep}: HTTP {resp.status_code}")
            except Exception as e:
                results[rep] = None
                service_errors.append(f"{rep}: {e}")

        if all(v is None for v in results.values()):
            if service_errors:
                return {
                    "status": "error",
                    "error": (
                        f"NCI CACTUS did not answer for '{identifier}', so whether "
                        "it is recognized is unknown: " + "; ".join(service_errors)
                    ),
                    "retryable": True,
                }
            return {
                "status": "error",
                "error": f"Could not resolve '{identifier}' — identifier not recognized",
                "retryable": False,
            }

        metadata = {
            "source": "NCI CACTUS Chemical Identifier Resolver",
            "resolve_all": True,
            "representations_requested": list(targets),
        }
        if service_errors:
            metadata["incomplete"] = True
            metadata["failed_representations"] = service_errors
        return {
            "status": "success",
            "data": {"identifier": identifier, **results},
            "metadata": metadata,
        }
