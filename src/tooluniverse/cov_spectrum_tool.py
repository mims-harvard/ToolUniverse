"""
CoV-Spectrum (GenSpectrum LAPIS) tools for ToolUniverse — open SARS-CoV-2 genomic
variant surveillance.

CoV-Spectrum serves the open, GenBank-derived SARS-CoV-2 sequence collection through
LAPIS (Lineage API for Sequences). These tools answer variant-lineage surveillance
questions: how prevalent a Pango lineage is over time or by location, and which
amino-acid or nucleotide mutations characterise a lineage. This is the open
counterpart to outbreak.info's GISAID-restricted genomics API, and is distinct from
Pathoplexus (non-SARS-CoV-2 LAPIS organisms) and Nextstrain (phylogenetic builds).

API: https://lapis.cov-spectrum.org/open/v2/sample/...  (public, no authentication)
Dataset: the open "sars_cov-2_nextstrain_open" collection (GenBank/INSDC-derived; it
excludes GISAID-only genomes, so absolute counts are a subset of the global total).
"""

import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

LAPIS_BASE = "https://lapis.cov-spectrum.org/open/v2"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)
# Fields that may be used to group aggregated counts (a prevalence breakdown).
_GROUP_FIELDS = ["date", "country", "region", "division", "pangoLineage"]
_GROUP_LOWER = {f.lower(): f for f in _GROUP_FIELDS}


# LAPIS matches these filter values exactly, case included: country="switzerland"
# answers count 0 while "Switzerland" answers 517. The service can enumerate the
# values it holds for each field, so a differently-cased name is corrected and an
# unknown one is refused instead of being reported as an absence of sequences.
_LOCATION_FIELDS = ("country", "region", "division")


def _match_key(value: str) -> str:
    """Case- and accent-insensitive key: 'zurich' must reach 'Zürich'."""
    stripped = unicodedata.normalize("NFKD", value)
    return "".join(c for c in stripped if not unicodedata.combining(c)).strip().lower()


def _comma_list(value: Any) -> List[str]:
    if not isinstance(value, str):
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _bounded_integer(
    arguments: Dict[str, Any],
    name: str,
    minimum: int,
    maximum: int,
) -> Tuple[Optional[int], Optional[Dict[str, str]]]:
    """Read an optional JSON integer without silently clamping bad input."""
    value = arguments.get(name)
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, int):
        return None, {
            "status": "error",
            "error": f"'{name}' must be an integer from {minimum} to {maximum}",
        }
    if not minimum <= value <= maximum:
        return None, {
            "status": "error",
            "error": f"'{name}' must be between {minimum} and {maximum} (received {value})",
        }
    return value, None


def _api_info(payload: Any) -> Optional[Dict[str, Any]]:
    """Preserve LAPIS response provenance (data version, software version)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("info"), dict):
        return None
    info = payload["info"]
    return {
        key: info.get(key)
        for key in ("dataVersion", "lapisVersion", "siloVersion", "requestInfo")
        if info.get(key) is not None
    }


@register_tool("CoVSpectrumTool")
class CoVSpectrumTool(BaseTool):
    """SARS-CoV-2 variant surveillance over the open CoV-Spectrum LAPIS instance.

    ``fields.operation`` selects the behaviour:

      - ``"aggregated"`` (default): sample counts matching the filters, optionally
        grouped by date/location/lineage — a lineage-prevalence breakdown.
      - ``"mutations"``: characteristic amino-acid or nucleotide mutations for the
        filtered sample set, above a proportion threshold.
    """

    # lower-cased value -> the spelling LAPIS holds, per field, for the life
    # of the process. One extra request per field, only when that field is used.
    _FIELD_VALUES: Dict[str, Dict[str, str]] = {}

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {}) or {}
        self.operation = fields.get("operation", "aggregated")
        self.timeout = fields.get("timeout", 30)

    # ---- shared helpers -------------------------------------------------
    def _known_values(self, field: str) -> Dict[str, str]:
        """The values LAPIS holds for one field, keyed by _match_key."""
        cached = CoVSpectrumTool._FIELD_VALUES.get(field)
        if cached is not None:
            return cached
        try:
            payload = self._get("aggregated", {"fields": [field]})
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            # Two spellings can fold to the same key -- division holds both
            # "USA" (65,981 sequences) and "Usa" (1) -- so the folded key keeps
            # the spelling with more sequences, and every exact spelling is
            # kept under itself so an exactly typed value always wins.
            values: Dict[str, str] = {}
            weights: Dict[str, int] = {}
            for row in rows:
                if not isinstance(row, dict) or not row.get(field):
                    continue
                value = str(row[field])
                count = row.get("count") or 0
                key = _match_key(value)
                if key not in values or count > weights.get(key, -1):
                    values[key] = value
                    weights[key] = count
            for row in rows:
                if isinstance(row, dict) and row.get(field):
                    values.setdefault(str(row[field]), str(row[field]))
        except Exception:
            values = {}
        if values:
            CoVSpectrumTool._FIELD_VALUES[field] = values
        return values

    def _canonical_location(self, field: str, value: str):
        """Return (canonical value, error). Case is corrected where possible."""
        known = self._known_values(field)
        if not known:
            # The enumeration could not be fetched; send the value unchanged
            # rather than refusing a request that may well be correct.
            return value, None
        match = known.get(value) or known.get(_match_key(value))
        if match:
            return match, None
        import difflib

        distinct = sorted(set(known.values()))
        close = difflib.get_close_matches(value, distinct, n=5, cutoff=0.6)
        suggestion = f" Did you mean: {', '.join(close)}?" if close else ""
        return None, {
            "status": "error",
            "error": (
                f"CoV-Spectrum holds no sequences under {field} '{value}', so "
                "the filter would have returned an empty count that reads as a "
                f"real absence.{suggestion} The open dataset has "
                f"{len(distinct)} distinct {field} values."
            ),
            "parameter": field,
        }

    def _filters(
        self, arguments: Dict[str, Any]
    ) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
        """Build LAPIS query params, an echo of the filters, and any error."""
        params: Dict[str, Any] = {}
        echo: Dict[str, Any] = {}

        lineage = (arguments.get("pango_lineage") or "").strip()
        if lineage:
            params["pangoLineage"] = lineage
            echo["pango_lineage"] = lineage

        aa = _comma_list(arguments.get("amino_acid_mutations"))
        if aa:
            params["aminoAcidMutations"] = aa
            echo["amino_acid_mutations"] = aa

        nuc = _comma_list(arguments.get("nucleotide_mutations"))
        if nuc:
            params["nucleotideMutations"] = nuc
            echo["nucleotide_mutations"] = nuc

        for arg_name in _LOCATION_FIELDS:
            val = (arguments.get(arg_name) or "").strip()
            if not val:
                continue
            canonical, location_error = self._canonical_location(arg_name, val)
            if location_error is not None:
                return params, echo, location_error
            params[arg_name] = canonical
            echo[arg_name] = canonical
            if canonical != val:
                echo[f"{arg_name}_as_given"] = val

        for arg_name, lapis_name in (("date_from", "dateFrom"), ("date_to", "dateTo")):
            val = (arguments.get(arg_name) or "").strip()
            if val:
                params[lapis_name] = val
                echo[arg_name] = val

        return params, echo, None

    def _get(self, endpoint: str, params: Dict[str, Any]) -> Any:
        resp = requests.get(
            f"{LAPIS_BASE}/sample/{endpoint}",
            params=params,
            headers={"Accept": "application/json", "User-Agent": _UA},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _http_error(e: requests.exceptions.HTTPError) -> Dict[str, Any]:
        detail = ""
        try:
            body = e.response.json()
            if isinstance(body, dict):
                detail = str(body.get("error") or body.get("detail") or body)
        except Exception:
            detail = (e.response.text or "")[:200]
        return {
            "status": "error",
            "error": f"CoV-Spectrum LAPIS HTTP {e.response.status_code}: {detail}".strip(),
        }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.operation == "mutations":
            return self._run_mutations(arguments)
        return self._run_aggregated(arguments)

    # ---- operations -----------------------------------------------------
    def _run_aggregated(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        params, echo, filter_error = self._filters(arguments)
        if filter_error is not None:
            return filter_error

        group_by = _comma_list(arguments.get("group_by"))
        resolved_group: List[str] = []
        for field in group_by:
            key = field.lower()
            if key not in _GROUP_LOWER:
                return {
                    "status": "error",
                    "error": (
                        f"'group_by' field '{field}' is not supported; "
                        f"choose from: {', '.join(_GROUP_FIELDS)}"
                    ),
                }
            resolved_group.append(_GROUP_LOWER[key])
        if resolved_group:
            params["fields"] = resolved_group

        limit, error = _bounded_integer(arguments, "limit", 1, 100000)
        if error:
            return error
        if limit is not None:
            params["limit"] = limit

        try:
            payload = self._get("aggregated", params)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CoV-Spectrum request timed out after {self.timeout}s",
            }
        except requests.exceptions.HTTPError as e:
            return self._http_error(e)
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"CoV-Spectrum request failed: {e}"}
        except ValueError:
            return {
                "status": "error",
                "error": "CoV-Spectrum returned a non-JSON response",
            }

        rows = payload.get("data", []) if isinstance(payload, dict) else []
        total = None
        if not resolved_group and len(rows) == 1 and isinstance(rows[0], dict):
            total = rows[0].get("count")
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "grouped_by": resolved_group or None,
                "filters": echo or None,
                "returned": len(rows),
                "total_count": total,
                "api_info": _api_info(payload),
                "dataset": "open (GenBank/INSDC-derived) — excludes GISAID-only genomes",
                "source": "CoV-Spectrum (GenSpectrum LAPIS)",
            },
        }

    def _run_mutations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        params, echo, filter_error = self._filters(arguments)
        if filter_error is not None:
            return filter_error

        raw_type = arguments.get("mutation_type")
        mtype = "aminoAcid" if raw_type is None else raw_type
        if not isinstance(mtype, str) or mtype.lower() not in {
            "aminoacid",
            "nucleotide",
        }:
            return {
                "status": "error",
                "error": "'mutation_type' must be 'aminoAcid' or 'nucleotide'",
            }
        endpoint = (
            "nucleotideMutations"
            if mtype.lower() == "nucleotide"
            else "aminoAcidMutations"
        )

        raw_min = arguments.get("min_proportion")
        if raw_min is None:
            min_proportion = 0.8
        elif isinstance(raw_min, bool) or not isinstance(raw_min, (int, float)):
            return {
                "status": "error",
                "error": "'min_proportion' must be a number from 0 to 1",
            }
        else:
            min_proportion = float(raw_min)
            if not 0 <= min_proportion <= 1:
                return {
                    "status": "error",
                    "error": "'min_proportion' must be between 0 and 1",
                }
        # Do not use ``raw_min or 0.8``: zero is the valid threshold for "all observed".
        params["minProportion"] = min_proportion

        limit, error = _bounded_integer(arguments, "limit", 1, 1000)
        if error:
            return error
        params["limit"] = (limit if limit is not None else 100) + 1

        try:
            payload = self._get(endpoint, params)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CoV-Spectrum request timed out after {self.timeout}s",
            }
        except requests.exceptions.HTTPError as e:
            return self._http_error(e)
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"CoV-Spectrum request failed: {e}"}
        except ValueError:
            return {
                "status": "error",
                "error": "CoV-Spectrum returned a non-JSON response",
            }

        cap = limit if limit is not None else 100
        raw_rows = payload.get("data", []) if isinstance(payload, dict) else []
        rows = raw_rows[:cap] if isinstance(raw_rows, list) else []
        has_more = isinstance(raw_rows, list) and len(raw_rows) > cap
        muts = [
            {
                "mutation": m.get("mutation"),
                "gene": m.get("sequenceName"),
                "position": m.get("position"),
                "from": m.get("mutationFrom"),
                "to": m.get("mutationTo"),
                "proportion": m.get("proportion"),
                "count": m.get("count"),
                "coverage": m.get("coverage"),
            }
            for m in rows
            if isinstance(m, dict)
        ]
        return {
            "status": "success",
            "data": muts,
            "metadata": {
                "mutation_type": endpoint,
                "min_proportion": min_proportion,
                "filters": echo or None,
                "returned": len(muts),
                "limit": cap,
                "has_more": has_more,
                "api_info": _api_info(payload),
                "dataset": "open (GenBank/INSDC-derived) — excludes GISAID-only genomes",
                "source": "CoV-Spectrum (GenSpectrum LAPIS)",
            },
        }
