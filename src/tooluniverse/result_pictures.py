"""Pictures in what a tool returns, for the AI app that asked.

A ``@remote_tool`` that returned its matplotlib figure answered the text "Figure(640x480)": a
success with nothing in it. MCP has a content type for pictures, so a figure, a Pillow image or
the bytes of an image file are sent as one, whether returned alone or anywhere in a dict or list.
"""

import io
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

# Sharp enough to read a figure's labels.
FIGURE_DPI = 150

# What one answer may carry. The Python MCP client stops at an answer of 1 MiB ("Server-sent event
# exceeded the 1048576 byte limit") and the caller then gets nothing, not even the numbers. Base64
# makes these 667 kB, and the text next to them, up to 100,000 characters, can take 300 kB more.
MAX_PICTURE_BYTES = 500_000
# Claude refuses a conversation with a picture wider or taller than this, or with many pictures.
MAX_SIDE = 8000
MAX_PICTURES = 20

# Values that hold no picture, by far the most frequent ones.
_PLAIN = (str, int, float, bool, type(None))

# matplotlib does not promise that two threads may draw at once.
_drawing = threading.Lock()

Picture = Tuple[bytes, str]


def _module(value: Any) -> str:
    return type(value).__module__.partition(".")[0]


def _is_a(value: Any, module: str, name: str) -> bool:
    """isinstance without importing the library: without it loaded there is no such object."""
    kind = getattr(sys.modules.get(module), name, None)
    return isinstance(kind, type) and isinstance(value, kind)


def _is_figure(value: Any) -> bool:
    return callable(getattr(value, "savefig", None))


def _figure_of(value: Any) -> Any:
    """The figure that a matplotlib or seaborn object is, or is drawn on."""
    for _ in range(5):  # an axes in a subfigure is two steps away from its figure
        value = getattr(value, "figure", None)
        if value is None or _is_figure(value):
            return value
    return None


def _file_type(data: bytes) -> Optional[str]:
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _source(value: Any) -> Any:
    """What to draw for this value: a figure, a Pillow image, image file bytes, or None."""
    if isinstance(value, io.BytesIO):
        value = value.getvalue()
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        return data if _file_type(data) else None
    if _is_a(value, "PIL.Image", "Image"):
        return value
    if _is_a(value, "matplotlib.artist", "Artist") or _module(value) == "seaborn":
        return _figure_of(value)
    return None


def _close(figure: Any) -> None:
    # pyplot keeps every figure until it is closed, and a shared tool runs for weeks.
    pyplot = sys.modules.get("matplotlib.pyplot")
    if pyplot is not None:
        pyplot.close(figure)


def _figure_file(figure: Any) -> bytes:
    side = max(figure.get_size_inches())
    buffer = io.BytesIO()
    with _drawing:
        figure.savefig(
            buffer,
            format="png",
            dpi=min(FIGURE_DPI, MAX_SIDE / side),
            bbox_inches="tight",
        )
    return buffer.getvalue()


def _fitted(image: Any, limit: int) -> Tuple[bytes, str, str]:
    """A Pillow image as a file of at most ``limit`` bytes: data, type, and what was given up."""
    full = image.size
    image.thumbnail((MAX_SIDE, MAX_SIDE))  # only ever makes it smaller
    if image.mode in ("CMYK", "YCbCr", "HSV"):
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    mime = "image/png"
    if buffer.tell() > limit:
        from PIL import Image

        if image.mode.startswith("I"):  # 16 bits a dot; converting would cut off at 255
            image = image.convert("I").point(lambda dot: dot * (1 / 256)).convert("L")
        # JPEG has no transparency: put it on white, as a page would.
        rgba = image.convert("RGBA")
        image = Image.new("RGB", image.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
        mime = "image/jpeg"
        while True:
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=85)
            if buffer.tell() <= limit or max(image.size) < 100:
                break
            image = image.resize([max(1, int(side * 0.7)) for side in image.size])
    note = ""
    if image.size != full:
        note = "; made smaller, {}x{} dots instead of {}x{}".format(*image.size, *full)
    return buffer.getvalue(), mime, note


def _drawn(source: Any, limit: int) -> Tuple[bytes, str, str]:
    if not isinstance(source, bytes):
        if not _is_figure(source):
            return _fitted(source.copy(), limit)
        source = _figure_file(source)
    try:
        from PIL import Image
    except ImportError:  # image file bytes made without Pillow
        if len(source) > limit:
            raise ValueError(f"{len(source):,} bytes are too many for an answer")
        return source, str(_file_type(source)), ""
    try:
        # An AI app can refuse the whole conversation over one broken picture.
        image = Image.open(io.BytesIO(source))
        image.load()
    except (OSError, SyntaxError, ValueError) as error:
        raise ValueError(f"the {len(source):,} bytes are not a whole image") from error
    with image:
        if len(source) <= limit and max(image.size) <= MAX_SIDE:
            return source, str(_file_type(source)), ""
        return _fitted(image.copy(), limit)


def take_pictures(result: Any) -> Tuple[Any, List[Picture]]:
    """Split a result into what is left to say in words and the pictures in it."""
    sources: Dict[int, Any] = {}  # in the order they are found

    def find(value: Any) -> None:
        if isinstance(value, _PLAIN):
            return
        source = _source(value)
        if source is not None:
            # One figure can be there many times: `return fig, ax`, or the bars of plt.bar().
            sources.setdefault(id(_kept(value, source)), source)
        elif isinstance(value, dict):
            for item in value.values():
                find(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                find(item)
        elif _is_object_array(value):
            find(value.tolist())

    find(result)
    if not sources:
        return result, []

    alone = _source(result) is not None
    pictures: List[Picture] = []
    texts: Dict[int, str] = {}
    left = MAX_PICTURE_BYTES
    for number, (key, source) in enumerate(sources.items(), start=1):
        try:
            if number > MAX_PICTURES:
                texts[key] = (
                    f"(picture {number}, left out: an answer carries {MAX_PICTURES} at most)"
                )
                continue
            # What small pictures do not use is there for the ones after them.
            share = left // (min(len(sources), MAX_PICTURES) - number + 1)
            data, mime, note = _drawn(source, share)
            pictures.append((data, mime))
            left -= len(data)
            texts[key] = f"(picture {len(pictures)}, attached{note})"
        except Exception as error:  # noqa: BLE001 - the numbers next to it still count
            if alone:
                raise
            reason = " ".join(str(error).split()) or type(error).__name__
            texts[key] = f"(picture that could not be drawn: {reason})"
        finally:
            if _is_figure(source):
                _close(source)

    def say(value: Any) -> Any:
        if isinstance(value, _PLAIN):
            return value
        source = _source(value)
        if source is not None:
            return texts[id(_kept(value, source))]
        if isinstance(value, dict):
            return {key: say(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            said = [say(item) for item in value]
            return said if isinstance(value, list) else tuple(said)
        if _is_object_array(value):
            return say(value.tolist())
        return value

    return say(result), pictures


def _kept(value: Any, source: Any) -> Any:
    """The object whose identity names the picture: it must outlive the search."""
    return value if isinstance(source, bytes) else source


def _is_object_array(value: Any) -> bool:
    """A numpy array of objects, such as the axes of plt.subplots(2, 2) or DataFrame.hist()."""
    return (
        _module(value) == "numpy"
        and getattr(value, "ndim", 0) > 0
        and getattr(value.dtype, "kind", "") == "O"
    )


def with_pictures(text: str, pictures: List[Picture]) -> Any:
    """The answer to an MCP call: the text, then each picture.

    No structured content, as in every other answer: a client that reads it reads only that, and
    would be told of a picture it never got.
    """
    from fastmcp.tools import ToolResult
    from fastmcp.utilities.types import Image

    return ToolResult(
        content=[
            text,
            *(
                Image(data=data, format=mime.partition("/")[2]).to_image_content()
                for data, mime in pictures
            ),
        ]
    )
