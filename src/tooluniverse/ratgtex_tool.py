"""Read-only access to the public RatGTEx v4 REST API."""

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool


@register_tool("RatGTExTool")
class RatGTExTool(BaseRESTTool):
    """Encode RatGTEx query parameters using its OpenAPI conventions."""

    def _build_params(self, args):
        params = super()._build_params(args)
        # RatGTEx rejects repeated query parameters. Lists must be comma-separated.
        for name, value in params.items():
            if isinstance(value, list):
                params[name] = ",".join(value)
            elif isinstance(value, bool):
                params[name] = str(value).lower()
        return params
