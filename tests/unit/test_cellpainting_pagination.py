from unittest.mock import patch

from tooluniverse.cellpainting_tool import CellPaintingTool


def test_every_field_image_in_a_well_is_returned_not_just_the_first():
    """A Cell Painting well is imaged at several fields of view, each a
    separate WellSample / image (6 per well on a typical plate). The tool
    returned only well_samples[0], dropping the rest -- five of six image
    links per well -- from a tool whose job is "image links for a plate".
    Every field is now listed with its image id, which is needed to fetch the
    pixels."""
    tool = CellPaintingTool({"name": "CellPainting_get_well_data"})
    payload = {
        "data": [
            {
                "@id": 1342122,
                "Row": 0,
                "Column": 0,
                "url:well": "https://idr.openmicroscopy.org/api/v0/m/wells/1342122/",
                "WellSamples": [
                    {
                        "@id": 11,
                        "Image": {"@id": 3407079, "url:image": "u0", "Name": "f0"},
                    },
                    {
                        "@id": 12,
                        "Image": {"@id": 3409378, "url:image": "u1", "Name": "f1"},
                    },
                    {
                        "@id": 13,
                        "Image": {"@id": 3409379, "url:image": "u2", "Name": "f2"},
                    },
                ],
            }
        ],
        "meta": {"offset": 0, "limit": 3, "maxLimit": 1000, "totalCount": 384},
    }
    with patch.object(
        tool, "_make_request", return_value={"ok": True, "data": payload}
    ):
        result = tool.run(
            {"operation": "get_well_data", "plate_id": 6208, "limit": 3, "offset": 0}
        )

    well = result["data"][0]
    assert well["n_images"] == 3
    assert [img["image_id"] for img in well["images"]] == [3407079, 3409378, 3409379]
    # the first field's link is preserved under the old key
    assert well["image_url"] == "u0"


def test_plate_rows_and_columns_are_returned():
    """A plate record carries Rows and Columns (16 x 24 = 384-well); the tool
    returned only plate_id and name, so the caller could not tell the plate
    format or how many wells to page through."""
    tool = CellPaintingTool({"name": "CellPainting_get_screen_plates"})
    payload = {"data": [{"@id": 6208, "Name": "24277", "Rows": 16, "Columns": 24}]}
    with patch.object(
        tool, "_make_request", return_value={"ok": True, "data": payload}
    ):
        result = tool.run({"operation": "get_screen_plates", "screen_id": 1251})

    plate = result["data"]["plates"][0]
    assert plate["rows"] == 16
    assert plate["columns"] == 24


def test_well_offset_is_forwarded_and_total_is_preserved():
    tool = CellPaintingTool({"name": "CellPainting_get_well_data"})
    payload = {
        "data": [
            {"@id": 4, "Row": 3, "Column": 0, "WellSamples": []},
            {"@id": 5, "Row": 4, "Column": 0, "WellSamples": []},
            {"@id": 6, "Row": 5, "Column": 0, "WellSamples": []},
        ],
        "meta": {"offset": 3, "limit": 3, "maxLimit": 1000, "totalCount": 384},
    }

    with patch.object(
        tool, "_make_request", return_value={"ok": True, "data": payload}
    ) as request:
        result = tool.run(
            {"operation": "get_well_data", "plate_id": 5104, "limit": 3, "offset": 3}
        )

    assert request.call_args.args[1] == {"limit": 3, "offset": 3}
    assert [well["well_id"] for well in result["data"]] == [4, 5, 6]
    assert result["pagination"] == {
        "total_count": 384,
        "returned": 3,
        "limit": 3,
        "offset": 3,
        "has_more": True,
        "next_offset": 6,
    }
