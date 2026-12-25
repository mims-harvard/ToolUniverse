"""BMRB archive-wide chemical shifts: a summary of all values and one page of rows."""

import json
import statistics
from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .response_cache import cached_text
from .tool_registry import register_tool

_URL = "https://api.bmrb.io/v2/search/chemical_shifts"
_VALUE = "Atom_chem_shift.Val"
_ENTRY = "Atom_chem_shift.Entry_ID"


def _summary(values: List[float], entries: int) -> Dict[str, Any]:
    ordered = sorted(values)

    def percentile(p: float) -> float:
        return ordered[round(p / 100 * (len(ordered) - 1))]

    return {
        "count": len(ordered),
        "entries": entries,
        "median": round(statistics.median(ordered), 3),
        "mean": round(statistics.fmean(ordered), 3),
        "standard_deviation": (
            round(statistics.stdev(ordered), 3) if len(ordered) > 1 else None
        ),
        "min": ordered[0],
        "max": ordered[-1],
        **{f"p{p}": percentile(p) for p in (1, 5, 25, 75, 95, 99)},
    }


@register_tool("BMRBChemicalShiftTool")
class BMRBChemicalShiftTool(BaseTool):
    """BMRB has no paging and no bounds here: it sends every row of the atom."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        comp = str(arguments.get("comp_id") or "").strip().upper()
        atom = str(arguments.get("atom_id") or "").strip().upper()
        if not comp or not atom:
            return {"status": "error", "error": "comp_id and atom_id are required"}
        try:
            limit = max(1, min(int(arguments.get("limit") or 100), 50000))
            offset = max(0, int(arguments.get("offset") or 0))
            low, high = (
                None if arguments.get(k) is None else float(arguments[k])
                for k in ("shift_low", "shift_high")
            )
        except (TypeError, ValueError) as e:
            return {"status": "error", "error": f"Not a number: {e}"}

        params = {"comp_id": comp, "atom_id": atom}

        def fetch() -> str:
            response = requests.get(
                _URL,
                params=params,
                headers={"Application": "tooluniverse"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.text

        try:
            table = json.loads(cached_text(_URL, params, fetch))
            columns = table["columns"]
            value_at, entry_at = columns.index(_VALUE), columns.index(_ENTRY)
            rows = [r for r in table["data"] if r[value_at] is not None]
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"BMRB request failed: {e}"}
        except (KeyError, TypeError, ValueError, IndexError) as e:
            return {
                "status": "error",
                "error": f"BMRB sent an answer in an unexpected form: {e}",
            }

        if not rows:
            return {
                "status": "error",
                "error": (
                    f"BMRB has no assigned shift for atom {atom} of {comp}. Use the "
                    "3-letter residue code (HIS) and the IUPAC atom name (CA, HB2)."
                ),
            }
        rows = [
            r
            for r in rows
            if (low is None or r[value_at] >= low)
            and (high is None or r[value_at] <= high)
        ]
        page = rows[offset : offset + limit]
        end = offset + len(page)
        return {
            "status": "success",
            "data": {
                "columns": columns,
                "summary": (
                    _summary(
                        [r[value_at] for r in rows], len({r[entry_at] for r in rows})
                    )
                    if rows
                    else {"count": 0}
                ),
                "total": len(rows),
                "returned": len(page),
                "offset": offset,
                "has_more": end < len(rows),
                "next_offset": end if end < len(rows) else None,
                "data": page,
            },
        }
