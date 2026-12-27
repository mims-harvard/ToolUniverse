"""
Cell Atlas Approximations Tool

Programmatic access to the Cell Atlas Approximations service
(https://atlasapprox.org), a cross-species collection of compressed
single-cell reference atlases spanning ~30 organisms (human, mouse,
zebrafish, fly, worm, plants, sponges, cnidarians and more). Each atlas
stores, per cell type, the average gene expression and the fraction of
cells expressing each gene, enabling fast cell-type-resolved queries
without downloading the underlying count matrices.

API base: https://api.atlasapprox.org/v1
No authentication required.

Reference: Yu, Carr & Zanini, "Compression of quantitative single-cell
atlases with cell atlas approximations" (atlasapprox.org).
"""

from typing import Dict, Any

import requests

from .base_tool import BaseTool
from .species_forms import INITIAL, species_params
from .tool_registry import register_tool

ATLASAPPROX_BASE_URL = "https://api.atlasapprox.org/v1"

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@register_tool("CellAtlasApproxTool")
class CellAtlasApproxTool(BaseTool):
    """Query the Cell Atlas Approximations REST API.

    Supported operations:
    - list_organisms: list all organisms with an approximated atlas
    - list_organs: list organs/tissues for an organism
    - list_celltypes: list cell types in an organism's organ
    - average_expression: mean expression of genes per cell type
    - fraction_detected: fraction of cells expressing each gene per cell type
    - marker_genes: top marker genes for a cell type in an organ
    - highest_measurement: cell types with highest expression of a gene
    - celltype_organs: organs in which a cell type is found
    - data_sources: source publication for each organism's atlas
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _BROWSER_UA})
        self.timeout = 30

    @species_params(organism=INITIAL)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = (
            arguments.get("operation")
            or self.tool_config.get("fields", {}).get("operation")
            or self.get_schema_const_operation()
        )
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }

        handlers = {
            "list_organisms": self._list_organisms,
            "list_organs": self._list_organs,
            "list_celltypes": self._list_celltypes,
            "average_expression": self._average_expression,
            "fraction_detected": self._fraction_detected,
            "marker_genes": self._marker_genes,
            "highest_measurement": self._highest_measurement,
            "celltype_organs": self._celltype_organs,
            "data_sources": self._data_sources,
        }

        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}. Available: {}".format(
                    operation, list(handlers.keys())
                ),
            }

        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "Cell Atlas Approximations API request timed out after 30s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to the Cell Atlas Approximations API",
            }
        except Exception as e:  # noqa: BLE001 - never raise from run()
            return {
                "status": "error",
                "error": "Cell Atlas Approximations error: {}".format(str(e)),
            }

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------
    def _get(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Perform a GET request and return a standard envelope."""
        response = self.session.get(
            "{}/{}".format(ATLASAPPROX_BASE_URL, endpoint),
            params=params,
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            message = None
            try:
                body = response.json()
                message = body.get("message") or body.get("error")
            except ValueError:
                message = None
            if not message:
                message = "HTTP {}".format(response.status_code)
            return {"status": "error", "error": str(message)}
        try:
            data = response.json()
        except ValueError:
            return {
                "status": "error",
                "error": "Non-JSON response from Cell Atlas Approximations API",
            }
        return {"status": "success", "data": data}

    @staticmethod
    def _require(arguments: Dict[str, Any], *names: str):
        for name in names:
            value = arguments.get(name)
            if value is None or (isinstance(value, str) and value.strip() == ""):
                return {
                    "status": "error",
                    "error": "Missing required parameter: {}".format(name),
                }
        return None

    @staticmethod
    def _join_features(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return ",".join(str(v) for v in value)
        return str(value)

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------
    def _list_organisms(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        params = {}
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("organisms", params)

    def _list_organs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism")
        if err:
            return err
        params = {"organism": arguments["organism"]}
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("organs", params)

    def _list_celltypes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "organ")
        if err:
            return err
        params = {"organism": arguments["organism"], "organ": arguments["organ"]}
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("celltypes", params)

    def _average_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "features")
        if err:
            return err
        organ = arguments.get("organ")
        celltype = arguments.get("celltype")
        if bool(organ) == bool(celltype):
            return {
                "status": "error",
                "error": "Provide exactly one of 'organ' or 'celltype'",
            }
        params = {
            "organism": arguments["organism"],
            "features": self._join_features(arguments["features"]),
        }
        if organ:
            params["organ"] = organ
        else:
            params["celltype"] = celltype
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("average", params)

    def _fraction_detected(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "features")
        if err:
            return err
        organ = arguments.get("organ")
        celltype = arguments.get("celltype")
        if bool(organ) == bool(celltype):
            return {
                "status": "error",
                "error": "Provide exactly one of 'organ' or 'celltype'",
            }
        params = {
            "organism": arguments["organism"],
            "features": self._join_features(arguments["features"]),
        }
        if organ:
            params["organ"] = organ
        else:
            params["celltype"] = celltype
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("fraction_detected", params)

    def _marker_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "organ", "celltype")
        if err:
            return err
        params = {
            "organism": arguments["organism"],
            "organ": arguments["organ"],
            "celltype": arguments["celltype"],
            "number": arguments.get("number") or 10,
        }
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("markers", params)

    def _highest_measurement(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "feature")
        if err:
            return err
        params = {
            "organism": arguments["organism"],
            "feature": arguments["feature"],
            "number": arguments.get("number") or 10,
        }
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("highest_measurement", params)

    def _celltype_organs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        err = self._require(arguments, "organism", "celltype")
        if err:
            return err
        params = {
            "organism": arguments["organism"],
            "celltype": arguments["celltype"],
        }
        if arguments.get("measurement_type"):
            params["measurement_type"] = arguments["measurement_type"]
        return self._get("celltype_location", params)

    def _data_sources(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self._get("data_sources", {})
