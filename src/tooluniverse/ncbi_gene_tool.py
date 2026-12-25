"""NCBI Gene and Protein lookups: plain E-utilities calls described in configuration."""

from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .ncbi_eutils_tool import wait_for_ncbi
from .tool_registry import register_tool


@register_tool("NCBIGeneRESTTool")
class NCBIGeneRESTTool(BaseRESTTool):
    """A configured E-utilities request that waits in the shared NCBI line.

    The request carries no key, so it always counts against the address.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        wait_for_ncbi()
        return super().run(arguments)
