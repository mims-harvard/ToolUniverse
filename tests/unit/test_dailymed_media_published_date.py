"""Guard: the DailyMed media resource surfaces its own publish date.

The media sub-resource's ``data`` block carries ``published_date`` -- the
publish date of the SPL version the images belong to -- alongside ``setid``,
``title``, ``spl_version`` and ``media``. ``GetSPLBySetIDTool`` rebuilt the
payload from four of those five keys and dropped ``published_date``, so a caller
displaying a label's figures had no "as of" date for them without a second call
to the history resource.

RED on the pre-fix payload (the key is absent); GREEN once it is carried through.
The mock mirrors the shape DailyMed returns for ``/spls/{setid}/media.json``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.dailymed_tool import GetSPLBySetIDTool

pytestmark = pytest.mark.unit


def test_media_payload_carries_published_date():
    tool = GetSPLBySetIDTool(
        {"name": "DailyMed_get_spl_media", "fields": {"resource": "media"}}
    )
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "data": {
            "setid": "59743092-bae1-4725-ac4b-c8a8b0a81c1e",
            "title": "METFORMIN HYDROCHLORIDE TABLET",
            "spl_version": 3,
            "published_date": "Dec 11, 2026",
            "media": [
                {"name": "fig1.jpg", "mime_type": "image/jpeg", "url": "http://x/1"}
            ],
        },
        "metadata": {},
    }

    with patch("tooluniverse.dailymed_tool.requests.get", return_value=resp):
        result = tool.run({"setid": "59743092-bae1-4725-ac4b-c8a8b0a81c1e"})

    assert result["status"] == "success"
    data = result["data"]
    assert data.get("published_date") == "Dec 11, 2026", (
        "the media resource's own published_date must reach the caller"
    )
    # The media list itself is still passed through intact.
    assert data["media"][0]["url"] == "http://x/1"
