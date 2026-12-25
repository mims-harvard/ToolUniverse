"""European Variation Archive variant queries.

EVA's variant endpoints return, for every variant, one `sourceEntries` block per
study that reported it, each carrying the genotypes of that study's samples.
Measured on 2026-12-24 for `genes/BRCA2/variants?limit=5`: 544 KB of which 97%
is `sourceEntries` (32 study entries on the first variant alone, ~4.4 KB of
`samplesData` each), and 150-395 s to answer a five-variant question. Asking
EVA to leave that block out gives the same five variants in 9.6 KB and 6 s.

So the genotype block is requested only when the caller asks for it, and the
answer says it was left out and how to get it.
"""

import copy
from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool

_OMITTED_NOTE = (
    "Per-study `sourceEntries` (study/file ids, cohort allele frequencies and "
    "per-sample genotypes) were not requested: they are ~110 KB per variant and "
    "made this call take minutes. Pass include_sample_data=true for the full "
    "records, variant by variant or in small pages."
)

# With the block EVA took 4 to 92 s for the same request; the usual 30 s limit
# made it fail after three attempts.
_SAMPLE_DATA_TIMEOUT = 120


@register_tool("EVAVariantsTool")
class EVAVariantsTool(BaseRESTTool):
    """EVA variants without the per-sample genotype blob unless asked for."""

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        params = super()._build_params(args)
        if not args.get("include_sample_data"):
            # EVA only accepts whole top-level fields here; the narrower
            # `sourceEntries.samplesData` is refused with
            # "Unrecognised exclude field".
            params["exclude"] = "sourceEntries"
        return params

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if (arguments or {}).get("include_sample_data"):
            # A copy, because one tool object serves concurrent calls.
            patient = copy.copy(self)
            patient.timeout = _SAMPLE_DATA_TIMEOUT
            return super(EVAVariantsTool, patient).run(arguments)
        result = super().run(arguments)
        if isinstance(result, dict) and result.get("status") != "error":
            result["omitted_fields_note"] = _OMITTED_NOTE
        return result
