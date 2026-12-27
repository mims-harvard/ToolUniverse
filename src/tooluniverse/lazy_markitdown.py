"""MarkItDown, imported when something is converted.

Importing markitdown brings in onnxruntime and costs about 40 MB and a second of
processor time. The tools that use it mostly search, and convert only now and then.
"""

from typing import Any

from .extras import _is_importable

MARKITDOWN_AVAILABLE = _is_importable("markitdown")


class MarkItDown:
    """Stands in for ``markitdown.MarkItDown()`` until it is first used."""

    def __init__(self) -> None:
        self._converter: Any = None

    def __getattr__(self, name: str) -> Any:
        # Only reached for what this class lacks: convert, convert_stream, ...
        if name.startswith("_"):
            raise AttributeError(name)
        if self._converter is None:
            from markitdown import MarkItDown as Converter

            self._converter = Converter()
        return getattr(self._converter, name)
