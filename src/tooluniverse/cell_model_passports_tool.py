# cell_model_passports_tool.py
"""
Sanger Cell Model Passports tools for ToolUniverse.

Cell Model Passports (https://cellmodelpassports.sanger.ac.uk) is the Wellcome
Sanger Institute's annotated catalogue of cancer cell-line and organoid models.
Its public JSON:API (https://api.cellmodelpassports.sanger.ac.uk) exposes, for
each model, the full clinical annotation of the donor patient and the original
tumour sample, and an inventory of the omics data files generated for the model
with their download locations.

These two capabilities are NOT provided by the existing DepMap tools, which
backend onto the same API but return only a 13-field molecular summary of a
model (DepMap_get_cell_line) and no data-file inventory at all:

- CellModelPassports_get_sample_annotation returns the COMPLETE donor-patient
  (~23 fields) and original-tumour sample (~58 fields) clinical record -- TNM
  stage, tumour grade, prior treatment, histopathology, mismatch-repair / IHC
  biomarker status, metastasis details, patient demographics -- of which
  DepMap_get_cell_line surfaces only 8.
- CellModelPassports_get_model_datafiles returns the per-model omics file
  inventory (WES/WGS/RNA-seq/CNV/methylation/CRISPR/...) with data type, file
  type, source and the EGA / Sanger-COG / ArrayExpress download URL.

For a model's molecular summary, gene essentiality or a name search, use the
DepMap_* tools. No authentication required (non-commercial use).
"""

from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .tool_registry import register_tool

CMP_BASE_URL = "https://api.cellmodelpassports.sanger.ac.uk"

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# Short attempts then one long one, as DepMapTool uses against this same host.
_ATTEMPTS = 4
_ATTEMPT_TIMEOUT = 8


@register_tool("CellModelPassportsTool")
class CellModelPassportsTool(BaseTool):
    """Query the Sanger Cell Model Passports JSON:API.

    Operations (selected per tool via ``fields.operation``):
      - ``get_sample_annotation``: full donor-patient + tumour-sample clinical
        record for a model.
      - ``get_model_datafiles``: omics data-file inventory + download URLs.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_sample_annotation"
        )

    # ------------------------------------------------------------------ #
    # dispatch
    # ------------------------------------------------------------------ #
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation", self.operation)
        if operation == "get_sample_annotation":
            return self._get_sample_annotation(arguments)
        if operation == "get_model_datafiles":
            return self._get_model_datafiles(arguments)
        return {
            "status": "error",
            "error": (
                f"Unknown operation '{operation}'. Valid operations: "
                "get_sample_annotation, get_model_datafiles."
            ),
        }

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _get(self, path: str, params: Optional[Dict[str, Any]] = None):
        """GET with the retry its sibling DepMapTool already had.

        api.cellmodelpassports.sanger.ac.uk stalls for the whole timeout and
        then fails on a large share of requests -- roughly one in three while
        this was measured on 2026-12-29 -- and both tools in this file had a
        bare 30 s request, so they answered "Cell Model Passports API timeout
        after 30s" on about that share of calls. DepMapTool._get hits the same
        host and already retries short attempts before one long final one;
        this is that same loop.
        """
        url = f"{CMP_BASE_URL}{path}"
        attempt_timeout = min(self.timeout, _ATTEMPT_TIMEOUT)
        for attempt in range(1, _ATTEMPTS + 1):
            last = attempt == _ATTEMPTS
            try:
                response = requests.get(
                    url,
                    params=params or {},
                    headers={"User-Agent": _USER_AGENT},
                    timeout=self.timeout if last else attempt_timeout,
                )
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if last:
                    raise
                continue
            if last or response.status_code < 500:
                return response
        raise AssertionError("unreachable")

    def _resolve_model_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return {"model_id": ...} or {"error": ...} / {"not_found": ...}.

        Accepts an explicit ``model_id`` (a Sanger SIDM accession, used as-is)
        or a ``model_name`` that is exactly one of the names of one model found
        by the API's /search/models endpoint.
        """
        model_id = arguments.get("model_id")
        model_name = arguments.get("model_name")
        if model_id:
            return {"model_id": str(model_id)}
        if not model_name:
            return {
                "error": "Provide either model_id (e.g. 'SIDM00846') or model_name (e.g. 'HeLa')."
            }

        resp = self._get("/search/models", params={"q": model_name, "page[size]": 20})
        resp.raise_for_status()
        hits = resp.json().get("data", []) or []
        if not hits:
            return {
                "not_found": (
                    f"No model matched name '{model_name}'. Punctuation counts in "
                    "this search: K562 is listed as K-562."
                )
            }

        def names(item: Dict[str, Any]) -> List[str]:
            return (item.get("attributes") or {}).get("names") or []

        try:
            model, _ = the_one_named(
                model_name,
                hits,
                (lambda m: names(m)[:1], names),
                id_of=lambda m: m.get("id"),
                describe=lambda m: f"{(names(m) or ['unnamed'])[0]} ({m.get('id')})",
                what="models",
                pass_instead="Pass the full name or the model_id of one of them.",
            )
        except NotOneRecord as error:
            return {"error": str(error)}
        return {"model_id": model.get("id")}

    @staticmethod
    def _indexed(included: List[Dict[str, Any]]) -> Dict[Any, Dict[str, Any]]:
        return {
            (inc.get("type"), str(inc.get("id"))): inc
            for inc in included
            if isinstance(inc, dict)
        }

    @staticmethod
    def _follow(
        node: Dict[str, Any], rel_name: str, index: Dict[Any, Dict[str, Any]]
    ) -> Dict[str, Any]:
        rel = (node.get("relationships") or {}).get(rel_name, {}).get("data")
        if isinstance(rel, list):
            rel = rel[0] if rel else None
        if not isinstance(rel, dict):
            return {}
        return index.get((rel.get("type"), str(rel.get("id"))), {})

    # ------------------------------------------------------------------ #
    # operations
    # ------------------------------------------------------------------ #
    def _get_sample_annotation(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resolved = self._resolve_model_id(arguments)
            if "error" in resolved:
                return {"status": "error", "error": resolved["error"]}
            if "not_found" in resolved:
                return {
                    "status": "success",
                    "data": None,
                    "message": resolved["not_found"],
                }
            model_id = resolved["model_id"]

            resp = self._get(
                f"/models/{model_id}",
                params={
                    "include": "sample,sample.tissue,sample.cancer_type,sample.patient"
                },
            )
            if resp.status_code == 404:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"Model not found: {model_id}",
                }
            resp.raise_for_status()
            body = resp.json()

            # /models/{id} answers HTTP 200 with `{"data": null}` for an id it
            # does not hold -- it never sends 404 -- so the `or {}` above
            # turned "no such model" into a successful answer whose every
            # field was null, with model_id echoed back as null. An agent that
            # asked for a model's TNM stage read that as "the annotation is
            # blank". get_model_datafiles below already answers this case
            # correctly, so the two siblings disagreed on the same input.
            item = body.get("data") or {}
            if not item:
                return {
                    "status": "success",
                    "data": None,
                    "message": (
                        f"Model not found: {model_id}. Cell Model Passports "
                        "identifies models by Sanger SIDM accession (e.g. "
                        "SIDM00846); a DepMap ACH- id is a different namespace "
                        "and will not resolve here."
                    ),
                }
            attrs = item.get("attributes", {}) or {}
            index = self._indexed(body.get("included", []) or [])

            sample = self._follow(item, "sample", index)
            sample_attrs = sample.get("attributes", {}) or {}
            tissue = self._follow(sample, "tissue", index).get("attributes", {}) or {}
            cancer = (
                self._follow(sample, "cancer_type", index).get("attributes", {}) or {}
            )
            patient = self._follow(sample, "patient", index)
            patient_attrs = patient.get("attributes", {}) or {}

            names = attrs.get("names") or []
            return {
                "status": "success",
                "data": {
                    "model_id": item.get("id"),
                    "model_names": [n for n in names if n],
                    "model_type": attrs.get("model_type"),
                    "tissue": tissue.get("name"),
                    "cancer_type": cancer.get("name"),
                    "sample_id": sample.get("id"),
                    "patient_id": patient.get("id"),
                    # The COMPLETE upstream clinical records, unabridged.
                    "sample": sample_attrs,
                    "patient": patient_attrs,
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Cell Model Passports API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Cell Model Passports API request failed: {str(e)}",
            }
        except Exception as e:  # pragma: no cover - defensive
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_model_datafiles(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resolved = self._resolve_model_id(arguments)
            if "error" in resolved:
                return {"status": "error", "error": resolved["error"]}
            if "not_found" in resolved:
                return {
                    "status": "success",
                    "data": None,
                    "message": resolved["not_found"],
                }
            model_id = resolved["model_id"]

            resp = self._get(f"/models/{model_id}/files")
            if resp.status_code == 404:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"Model not found: {model_id}",
                }
            resp.raise_for_status()
            rows = resp.json().get("data", []) or []

            files = []
            for row in rows:
                a = row.get("attributes", {}) or {}
                meta = a.get("meta", {}) or {}
                files.append(
                    {
                        "file_id": row.get("id"),
                        "category": a.get("category"),
                        "url": a.get("url"),
                        "size": a.get("size"),
                        "checksum": a.get("checksum"),
                        "data_type": meta.get("data_type"),
                        "data_type_abbr": meta.get("data_type_abbr"),
                        "filetype": meta.get("filetype"),
                        "level": meta.get("level"),
                        "method": meta.get("method"),
                        "data_source": meta.get("data_source"),
                        "dataset_id": meta.get("dataset_id"),
                        # Microarray rows carry no dataset_id; dataset_model_id
                        # is then their only dataset/sample identifier, so
                        # dropping it left those files with no dataset linkage.
                        "dataset_model_id": meta.get("dataset_model_id"),
                        # "0"/"1": whether this file fed the model's reference
                        # molecular annotation (provenance for the DepMap view).
                        # Some rows spell the key with spaces -- HeLa's file
                        # 7857 carries "used for annotation": "0" -- so reading
                        # only the underscored name reported null on rows that
                        # do record it.
                        "used_for_annotation": (
                            meta.get("used_for_annotation")
                            if meta.get("used_for_annotation") is not None
                            else meta.get("used for annotation")
                        ),
                    }
                )

            return {
                "status": "success",
                "data": {
                    "model_id": model_id,
                    "count": len(files),
                    "files": files,
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Cell Model Passports API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Cell Model Passports API request failed: {str(e)}",
            }
        except Exception as e:  # pragma: no cover - defensive
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}
