"""BaseRESTTool for services that take a species in one spelling only."""

from typing import Any, Dict

from .base_rest_tool import BaseRESTTool
from .species_forms import FORMS, run_with_species
from .tool_registry import register_tool


@register_tool("SpeciesRESTTool")
class SpeciesRESTTool(BaseRESTTool):
    """A BaseRESTTool whose ``fields.species_params`` names its species parameters."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        declared = self.tool_config["fields"].get("species_params") or {}
        forms = {name: FORMS[form] for name, form in declared.items()}
        return run_with_species(super().run, arguments, forms)
