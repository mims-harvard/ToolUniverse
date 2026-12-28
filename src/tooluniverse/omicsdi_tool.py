# omicsdi_tool.py
"""OmicsDI dataset search tool for ToolUniverse.

OmicsDI's search endpoint silently ignores omics_type/organism/tissue when
sent as separate query params -- confirmed live (e.g. requesting
omics_type=Proteomics still returns Transcriptomics-dominated results).
The upstream API only respects these as Lucene clauses folded into the
`query` string itself (e.g. `query AND omics_type:"Proteomics"`), so this
tool builds that composite query before delegating to BaseRESTTool.

Organism and tissue need more. The organism is filed as `TAXONOMY`, by taxon id,
and a data set that has no organism (or tissue) at all passes any clause on it:
`Alzheimer` finds 12,702 data sets, `Alzheimer AND TAXONOMY:"10090"` 11,578, and
11,170 with an id that does not exist. Taking the last from the second leaves the
408 of mouse.
"""

from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .species_forms import TAXID, species_params
from .tool_registry import register_tool

# Parameter: (field, a value that no data set has).
_FIELDS = {
    "organism": ("TAXONOMY", "99999999"),
    "tissue": ("tissue", "no_such_tissue"),
}


@register_tool("OmicsDITool")
class OmicsDITool(BaseRESTTool):
    @species_params(organism=TAXID)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = dict(arguments)
        query = arguments.get("query", "")
        omics_type = arguments.pop("omics_type", None)
        if omics_type:
            query = (
                f'{query} AND omics_type:"{omics_type}"'
                if query
                else (f'omics_type:"{omics_type}"')
            )
        wanted, unfiled = query, []
        for name, (field, nothing) in _FIELDS.items():
            value = arguments.pop(name, None)
            if value:
                wanted += f' AND {field}:"{value}"'
                unfiled.append(f'({query} AND {field}:"{nothing}")')
        if unfiled:
            wanted = " NOT ".join([f"({wanted})", *unfiled])
        if wanted:
            arguments["query"] = wanted
        return super().run(arguments)
