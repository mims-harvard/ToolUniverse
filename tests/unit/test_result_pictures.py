"""A figure a shared tool returns reaches the colleague's AI app as a picture.

Measured through the hosted service: `return fig` answered {"result": "Figure(640x480)"}, a
success with nothing in it, and assistants that noticed wrapped the PNG as base64 text.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import struct
import subprocess
import sys
import time
import types
import zlib

import pytest

from tooluniverse import mcp_tool_registry as registry
from tooluniverse.result_pictures import (
    MAX_PICTURE_BYTES,
    MAX_PICTURES,
    MAX_SIDE,
    take_pictures,
)


def _chunk(name, data):
    body = name + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


PNG = (
    b"\x89PNG\r\n\x1a\n"
    + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    + _chunk(b"IDAT", zlib.compress(b"\x00\x00"))
    + _chunk(b"IEND", b"")
)


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry, "_mcp_tool_registry", {})
    monkeypatch.setattr(registry, "_mcp_server_configs", {})
    monkeypatch.setattr(registry, "_unported_tools", [])


@pytest.fixture
def plots(monkeypatch):
    """Stands in for matplotlib, which CI does not install."""

    class Artist:
        figure = None

    class Axes(Artist):
        def __init__(self, figure):
            self.figure = figure

    class Figure(Artist):
        def __init__(self, broken=False, size=(6, 4)):
            self.figure, self.broken, self.size = self, broken, size
            opened.append(self)

        def get_size_inches(self):
            return self.size

        def savefig(self, buffer, **options):
            if self.broken:
                raise ValueError("Expected \\\\frac{num}{den}")
            self.dpi = options["dpi"]
            buffer.write(PNG)

    opened = []
    artist = types.ModuleType("matplotlib.artist")
    artist.Artist = Artist
    pyplot = types.ModuleType("matplotlib.pyplot")
    pyplot.close = opened.remove
    monkeypatch.setitem(sys.modules, "matplotlib.artist", artist)
    monkeypatch.setitem(sys.modules, "matplotlib.pyplot", pyplot)
    return types.SimpleNamespace(Figure=Figure, Axes=Axes, opened=opened)


async def call(function):
    """What an MCP client receives from a served @remote_tool function."""
    async with served(function) as client:
        return (await client.call_tool(function.__name__, {})).content


@contextlib.asynccontextmanager
async def served(function, **options):
    from fastmcp import Client

    from tooluniverse import ToolUniverse
    from tooluniverse.smcp import SMCP

    registry.remote_tool(function)
    [info] = registry.collect_tools_for_serve(8765)
    universe = ToolUniverse(
        tool_files={}, keep_default_tools=False, load_workspace=False
    )
    universe.register_custom_tool(
        tool_class=info["class"],
        tool_name=info["type"],
        tool_config={
            "name": info["name"],
            "type": info["type"],
            "description": info["description"],
            "parameter": info["parameter_schema"],
        },
        instantiate=True,
    )
    server = SMCP(
        name="pictures",
        tooluniverse_config=universe,
        search_enabled=False,
        strict_input_schemas=True,
        **options,
    )
    try:
        async with Client(server) as client:
            yield client
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_a_returned_figure_arrives_as_a_picture():
    pyplot = pytest.importorskip("matplotlib.pyplot")
    pyplot.switch_backend("Agg")

    def plot_scores():
        """Plot."""
        figure, axes = pyplot.subplots()
        axes.bar(["a", "b"], [1, 2])
        return figure

    text, picture = await call(plot_scores)

    assert picture.type == "image"
    assert base64.b64decode(picture.data).startswith(PNG[:8])
    assert "attached" in json.loads(text.text)["result"]
    assert pyplot.get_fignums() == []


@pytest.mark.asyncio
async def test_a_picture_next_to_numbers_keeps_the_numbers():
    def report():
        """Report."""
        return {"score": 0.5, "plot": PNG}

    text, picture = await call(report)

    assert json.loads(text.text) == {"score": 0.5, "plot": "(picture 1, attached)"}
    assert base64.b64decode(picture.data) == PNG


@pytest.mark.asyncio
async def test_an_answer_without_pictures_is_one_text():
    def score():
        """Score."""
        return {"score": 0.5}

    [text] = await call(score)

    assert json.loads(text.text) == {"score": 0.5}


def test_axes_and_pillow_images_are_pictures():
    pyplot = pytest.importorskip("matplotlib.pyplot")
    image = pytest.importorskip("PIL.Image")
    pyplot.switch_backend("Agg")

    _, pictures = take_pictures([pyplot.subplots()[1], image.new("RGB", (4, 4))])

    assert [mime for _, mime in pictures] == ["image/png", "image/png"]


def test_a_figure_too_large_for_one_answer_is_made_smaller():
    np = pytest.importorskip("numpy")
    pyplot = pytest.importorskip("matplotlib.pyplot")
    pyplot.switch_backend("Agg")
    figure, axes = pyplot.subplots(figsize=(8, 8))
    axes.imshow(np.random.default_rng(0).random((600, 600, 3)), interpolation="none")

    said, [(data, _)] = take_pictures(figure)

    assert len(data) <= MAX_PICTURE_BYTES
    assert "made smaller" in said


def test_a_figure_is_found_wherever_it_is(plots):
    figure = plots.Figure()

    said, pictures = take_pictures({"ic50": 3.2, "plots": {"fits": [figure]}})

    assert said == {"ic50": 3.2, "plots": {"fits": ["(picture 1, attached)"]}}
    assert pictures == [(PNG, "image/png")]
    assert plots.opened == []


def test_a_figure_and_its_axes_are_one_picture(plots):
    """`return plt.subplots()`; plt.bar() gives one object for each bar."""
    np = pytest.importorskip("numpy")
    figure = plots.Figure()
    grid = np.array([[plots.Axes(figure)], [plots.Axes(figure)]], dtype=object)

    said, pictures = take_pictures((figure, plots.Axes(figure), grid))

    one = "(picture 1, attached)"
    assert said == (one, one, [[one], [one]])
    assert len(pictures) == 1


def test_numbers_survive_a_figure_that_cannot_be_drawn(plots):
    """A mistake in a label's formula shows only when the figure is drawn."""
    said, pictures = take_pictures({"ic50": 3.2, "plot": plots.Figure(broken=True)})

    assert said["ic50"] == 3.2
    assert "could not be drawn" in said["plot"] and "frac" in said["plot"]
    assert pictures == [] and plots.opened == []
    with pytest.raises(ValueError, match="frac"):
        take_pictures(plots.Figure(broken=True))
    assert plots.opened == []


def test_a_very_long_figure_stays_within_what_ai_apps_take(plots):
    figure = plots.Figure(size=(8, 500))

    take_pictures(figure)

    assert figure.dpi * 500 <= MAX_SIDE


def test_too_many_pictures_are_left_out_and_it_says_so(plots):
    said, pictures = take_pictures([plots.Figure() for _ in range(MAX_PICTURES + 2)])

    assert len(pictures) == MAX_PICTURES
    assert "left out" in said[-1] and "attached" in said[MAX_PICTURES - 1]
    assert plots.opened == []


def test_an_image_wider_than_ai_apps_take_is_made_smaller():
    """Only the figure path was covered: a wide image is few bytes, so no budget shrinks it."""
    image = pytest.importorskip("PIL.Image")

    said, [(data, _)] = take_pictures(image.new("RGB", (MAX_SIDE + 1, 10)))

    with image.open(io.BytesIO(data)) as shown:
        assert max(shown.size) == MAX_SIDE
    assert f"{MAX_SIDE}x10 dots instead of {MAX_SIDE + 1}x10" in said


def test_all_pictures_together_fit_in_one_answer():
    np = pytest.importorskip("numpy")
    image = pytest.importorskip("PIL.Image")
    dots = np.random.default_rng(0).integers(0, 255, (900, 900, 3), dtype=np.uint8)
    file = io.BytesIO()
    image.fromarray(dots).save(file, format="PNG")

    said, pictures = take_pictures(
        {"image": image.fromarray(dots), "bytes": file.getvalue(), "file": file}
    )

    assert len(pictures) == 3
    assert sum(len(data) for data, _ in pictures) <= MAX_PICTURE_BYTES
    assert all("made smaller" in text for text in said.values())


def test_a_large_16_bit_image_keeps_its_brightness():
    """Microscope images; Pillow's own conversion turns all above 255 white."""
    np = pytest.importorskip("numpy")
    image = pytest.importorskip("PIL.Image")
    dots = np.random.default_rng(0).integers(0, 40_000, (1000, 1000), dtype=np.uint16)

    _, [(data, _)] = take_pictures(image.fromarray(dots))

    shown = np.asarray(image.open(io.BytesIO(data)))
    assert abs(shown.mean() - 20_000 / 256) < 3


def test_a_broken_image_file_is_not_sent():
    pytest.importorskip("PIL.Image")

    said, pictures = take_pictures({"n": 1, "plot": PNG[:30]})

    assert said["n"] == 1 and "not a whole image" in said["plot"]
    assert pictures == []


def test_plain_answers_do_not_load_the_picture_libraries():
    code = (
        "import sys; from tooluniverse.result_pictures import take_pictures; "
        "take_pictures({'a': [1.5, 'x', b'y']}); "
        "print([m for m in ('matplotlib', 'PIL', 'numpy') if m in sys.modules "
        "and m not in before])"
    )
    code = "import sys, tooluniverse; before = set(sys.modules); " + code
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip().splitlines()[-1] == "[]"


@pytest.mark.asyncio
async def test_an_answer_does_not_wait_for_the_calls_behind_it():
    """With all workers busy, a second trip through the queue made the first caller wait for all."""

    def slow():
        """Slow."""
        time.sleep(0.3)
        return 1

    done = []
    async with served(slow, max_workers=1) as client:

        async def one():
            await client.call_tool("slow", {})
            done.append(time.monotonic())

        await asyncio.gather(*[one() for _ in range(4)])

    assert done[-1] - done[0] > 0.6


@pytest.mark.asyncio
async def test_pictures_are_not_hidden_behind_a_structured_answer():
    """A client that reads structured content reads only that; no other answer has any."""

    def plot():
        """Plot."""
        return PNG

    async with served(plot) as client:
        answer = await client.call_tool("plot", {})

    assert answer.structured_content is None
    assert [block.type for block in answer.content] == ["text", "image"]


@pytest.mark.parametrize("value", ["text", b"other bytes", None, {"a": 1}, [1, 2], 3])
def test_everything_else_is_left_as_it_was(value):
    assert take_pictures(value) == (value, [])


@pytest.mark.parametrize("already, expected", [(None, "Agg"), ("pdf", "pdf")])
def test_a_served_file_does_not_open_windows(monkeypatch, tmp_path, already, expected):
    """matplotlib's macOS and Tk backends end or fail the process when a worker thread draws.

    A backend the owner chose is left alone: they may be writing PDFs.
    """
    import argparse
    import os

    from tooluniverse import cli

    monkeypatch.setenv("MPLBACKEND", "x")
    if already is None:
        monkeypatch.delenv("MPLBACKEND")
    else:
        monkeypatch.setenv("MPLBACKEND", already)
    tool = tmp_path / "tool.py"
    tool.write_text(f"import os\nassert os.environ['MPLBACKEND'] == {expected!r}\n")

    with pytest.raises(ValueError, match="no remote tools found"):
        cli._start_remote_tool_server(
            argparse.Namespace(
                files=[str(tool)],
                name=None,
                port=8765,
                host="127.0.0.1",
                workers=1,
                share=False,
            )
        )
    assert os.environ["MPLBACKEND"] == expected
