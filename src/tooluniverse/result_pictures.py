"""Pictures in what a tool returns, for the AI app that asked.

A ``@remote_tool`` that returned its matplotlib figure answered the text "Figure(640x480)": a
success with nothing in it. MCP has a content type for pictures, so a figure, a Pillow image or
the bytes of an image file are sent as one, whether returned alone or as an item of a dict or list.
"""

import io
import sys
from typing import Any, List, Optional, Tuple

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

# A figure is drawn sharp enough to read its labels; one that comes out large is drawn again
# smaller, because AI apps refuse pictures of several megabytes.
FIGURE_DPI = 150
SMALL_FIGURE_DPI = 72
LARGE_PICTURE_BYTES = 2_000_000

Picture = Tuple[bytes, str]


def _figure_png(figure: Any) -> bytes:
    data = b""
    for dpi in (FIGURE_DPI, SMALL_FIGURE_DPI):
        buffer = io.BytesIO()
        figure.savefig(buffer, format="png", dpi=dpi, bbox_inches="tight")
        data = buffer.getvalue()
        if len(data) <= LARGE_PICTURE_BYTES:
            break
    # pyplot keeps every figure until it is closed, and a shared tool runs for weeks.
    pyplot = sys.modules.get("matplotlib.pyplot")
    if pyplot is not None:
        pyplot.close(getattr(figure, "figure", figure))
    return data


def as_picture(value: Any) -> Optional[Picture]:
    """The picture a value is, or None."""
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        for signature, mime in _SIGNATURES:
            if data.startswith(signature):
                return data, mime
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return data, "image/webp"
        return None
    module = type(value).__module__.partition(".")[0]
    if module == "PIL" and callable(getattr(value, "save", None)):
        buffer = io.BytesIO()
        value.save(buffer, format="PNG")
        return buffer.getvalue(), "image/png"
    if module == "matplotlib" and not callable(getattr(value, "savefig", None)):
        value = getattr(value, "figure", None)  # an Axes: the figure it is drawn on
    if module in ("matplotlib", "seaborn") and callable(
        getattr(value, "savefig", None)
    ):
        return _figure_png(value), "image/png"
    return None


def take_pictures(result: Any) -> Tuple[Any, List[Picture]]:
    """Split a result into what is left to say in words and the pictures in it."""
    pictures: List[Picture] = []

    def take(value: Any) -> Any:
        picture = as_picture(value)
        if picture is None:
            return value
        pictures.append(picture)
        return f"(picture {len(pictures)}, attached)"

    if isinstance(result, dict):
        rest: Any = {key: take(value) for key, value in result.items()}
    elif isinstance(result, (list, tuple)):
        rest = [take(value) for value in result]
    else:
        rest = take(result)
    return (rest, pictures) if pictures else (result, [])


def with_pictures(text: str, pictures: List[Picture]) -> Any:
    """The answer to an MCP call: the text, then each picture."""
    from fastmcp.tools import ToolResult
    from fastmcp.utilities.types import Image

    return ToolResult(
        content=[
            text,
            *(
                Image(data=data, format=mime.partition("/")[2]).to_image_content()
                for data, mime in pictures
            ),
        ],
        structured_content={"result": text},
    )
