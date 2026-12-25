"""A figure a shared tool returns reaches the colleague's AI app as a picture.

Measured through the hosted service: `return fig` answered {"result": "Figure(640x480)"}, a
success with nothing in it, and assistants that noticed wrapped the PNG as base64 text.
"""

from __future__ import annotations

import base64
import json

import pytest

from tooluniverse import mcp_tool_registry as registry
from tooluniverse.result_pictures import LARGE_PICTURE_BYTES, take_pictures

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry, "_mcp_tool_registry", {})
    monkeypatch.setattr(registry, "_mcp_server_configs", {})
    monkeypatch.setattr(registry, "_unported_tools", [])


async def call(function):
    """What an MCP client receives from a served @remote_tool function."""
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
    )
    try:
        async with Client(server) as client:
            return (await client.call_tool(function.__name__, {})).content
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


def test_a_figure_too_large_for_ai_apps_is_drawn_smaller():
    np = pytest.importorskip("numpy")
    pyplot = pytest.importorskip("matplotlib.pyplot")
    pyplot.switch_backend("Agg")
    figure, axes = pyplot.subplots(figsize=(8, 8))
    axes.imshow(np.random.default_rng(0).random((600, 600, 3)), interpolation="none")

    _, [(data, _)] = take_pictures(figure)

    assert len(data) <= LARGE_PICTURE_BYTES


@pytest.mark.parametrize("value", ["text", b"other bytes", None, {"a": 1}, [1, 2], 3])
def test_everything_else_is_left_as_it_was(value):
    assert take_pictures(value) == (value, [])


def test_a_served_file_does_not_open_windows(monkeypatch, tmp_path):
    """matplotlib's macOS and Tk backends end or fail the process when a worker thread draws."""
    import argparse
    import os

    from tooluniverse import cli

    monkeypatch.setenv("MPLBACKEND", "x")
    monkeypatch.delenv("MPLBACKEND")
    tool = tmp_path / "tool.py"
    tool.write_text("import os\nassert os.environ['MPLBACKEND'] == 'Agg'\n")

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
    assert os.environ["MPLBACKEND"] == "Agg"
