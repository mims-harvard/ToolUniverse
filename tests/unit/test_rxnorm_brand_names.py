"""RxNorm_get_drug_names promises generic names, also when asked for a brand."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.rxnorm_tool import RxNormTool

pytestmark = pytest.mark.unit
BRAND = {"rxcui": "202433", "name": "Tylenol", "tty": "BN"}
INGREDIENT = {"rxcui": "161", "name": "acetaminophen", "tty": "IN"}


def _get(url, params=None, timeout=None):
    params = params or {}
    if url.endswith("/rxcui.json"):
        body = {"idGroup": {"rxnormId": ["202433"]}}
    elif url.endswith("/related.json") and "tradename_of" in params["rela"].split():
        body = {"relatedGroup": {"conceptGroup": [{"conceptProperties": [INGREDIENT]}]}}
    elif url.endswith("/related.json"):
        body = {"relatedGroup": {}}
    elif url.endswith("/properties.json"):
        body = {"properties": BRAND}
    else:
        body = {}
    return MagicMock(status_code=200, json=lambda: body)


@patch("tooluniverse.rxnorm_tool.requests.get", side_effect=_get)
def test_a_brand_lists_its_ingredient(_requests):
    """Tylenol answered with the one name 'Tylenol'."""
    tool = RxNormTool({"name": "RxNorm_get_drug_names", "type": "RxNormTool"})
    result = tool.run({"drug_name": "Tylenol"})
    assert result["names"] == ["acetaminophen", "Tylenol"]
    assert [(c["name"], c["tty"]) for c in result["concepts"]] == [
        ("acetaminophen", "IN")
    ]
