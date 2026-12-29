"""Identifiers.org compact-identifier resolution.

The resolver at ``resolver.api.identifiers.org`` takes a compact identifier,
and for 46 of its 870 namespaces (``namespaceEmbeddedInLui: true`` in the
Identifiers.org registry -- chebi, go, doid, mgi, cl, so, fma, sbo, ma ...)
the local identifier itself carries the prefix: ChEBI's pattern is
``^CHEBI:\\d+$`` and GO's is ``^GO:\\d{7}$``.

Measured against the live resolver on 2026-12-29:

    chebi:CHEBI:15377   HTTP 400 ("is NOT A NAMESPACE")
    chebi:15377         HTTP 400 (does not match '^CHEBI:\\d+$')
    chebi/CHEBI:15377   HTTP 200
    go:0006915          HTTP 400   <- the registry's own sampleId for go
    go:GO:0006915       HTTP 400
    go/GO:0006915       HTTP 200
    uniprot/P04637      HTTP 200
    ncbigene/7157       HTTP 200

So the ``{namespace}:{local_id}`` form this tool used could not resolve any of
those 46 namespaces, whichever way the caller split the identifier. The
``{namespace}/{local_id}`` path form resolves both kinds, and this class adds
the one thing the path form still cannot do by itself: when the resolver
rejects a bare local id against a pattern that begins with ``^PREFIX:``, it
retries once with that prefix prepended, so ``namespace='go',
local_id='0006915'`` -- the registry's own example -- resolves.
"""

import re
from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool

# "... DOES NOT MATCH local IDs definition pattern '^CHEBI:\d+$'"
_PATTERN_PREFIX = re.compile(
    r"pattern\s*'\^([A-Za-z][A-Za-z0-9._-]*):",
)


@register_tool("IdentifiersOrgResolveTool")
class IdentifiersOrgResolveTool(BaseRESTTool):
    """Resolve ``namespace`` + ``local_id`` through Identifiers.org."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        args = dict(arguments or {})
        namespace = args.get("namespace")
        local_id = args.get("local_id")
        if not isinstance(namespace, str) or not namespace.strip():
            return {
                "status": "error",
                "error": "namespace must be a non-empty string (e.g. 'uniprot', 'chebi', 'go')",
            }
        if not isinstance(local_id, str) or not local_id.strip():
            return {
                "status": "error",
                "error": "local_id must be a non-empty string (e.g. 'P04637', 'CHEBI:15377')",
            }
        namespace = namespace.strip()
        local_id = local_id.strip()

        args["namespace"] = namespace
        args["local_id"] = local_id
        result = super().run(args)

        # The resolver's refusal names the pattern it checked against, so the
        # spelling it wants can be read off the answer rather than guessed:
        # "pattern '^CHEBI:\\d+$'" means the local id carries CHEBI:, and a
        # caller who gave a bare 15377, or wrote the prefix in the namespace's
        # own lower case, is one retry away from the right identifier.
        candidate = self._respelled(namespace, local_id, result)
        if not candidate:
            return result
        retried = super().run({**args, "local_id": candidate})
        if not isinstance(retried, dict):
            return result
        if retried.get("status") != "error":
            retried["resolved_local_id"] = candidate
            retried["local_id_note"] = (
                f"Identifiers.org embeds the namespace in the local identifier "
                f"for '{namespace}': '{local_id}' was resolved as "
                f"'{candidate}'."
            )
        return retried

    @classmethod
    def _respelled(cls, namespace: str, local_id: str, result: Any) -> str:
        """A second spelling of ``local_id`` worth trying, or ``""``."""
        if not isinstance(result, dict) or result.get("status") != "error":
            return ""
        message = f"{result.get('error', '')} {result.get('detail', '')}"
        match = _PATTERN_PREFIX.search(message)
        if match:
            embedded = match.group(1)
            bare = local_id
            if bare.lower().startswith(embedded.lower() + ":"):
                bare = bare[len(embedded) + 1 :]
            candidate = f"{embedded}:{bare}" if bare else ""
        elif local_id.lower().startswith(namespace.lower() + ":"):
            # No prefix in the pattern, so a leading "<namespace>:" is the
            # caller repeating the CURIE and not part of the local id.
            candidate = local_id[len(namespace) + 1 :]
        else:
            return ""
        return candidate if candidate and candidate != local_id else ""
