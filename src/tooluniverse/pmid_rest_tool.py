"""REST tools whose main argument is a PubMed ID."""

from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .ncbi_eutils_tool import pmid_argument
from .tool_registry import register_tool


@register_tool("PMIDRESTTool")
class PMIDRESTTool(BaseRESTTool):
    """BaseRESTTool that refuses anything but PMIDs where PMIDs are expected.

    ``fields.pmid_params`` names the parameters. With ``fields.single_pmid`` the
    service takes one: Europe PMC answers a list with "0 citations".
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        fields = self.tool_config.get("fields", {})
        arguments = dict(arguments or {})
        # `source` picks another Europe PMC database, whose ids are not PMIDs.
        if arguments.get("source") in (None, "", "MED"):
            for key in fields.get("pmid_params") or []:
                if arguments.get(key) in (None, ""):
                    continue
                try:
                    pmids = pmid_argument(arguments[key])
                    if fields.get("single_pmid") and "," in pmids:
                        raise ValueError(
                            f"This tool takes one PMID per call, not {pmids}. "
                            "Call it once for each."
                        )
                except ValueError as error:
                    return {
                        "status": "error",
                        "error": str(error),
                        "parameter": key,
                    }
                arguments[key] = pmids
        return super().run(arguments)
