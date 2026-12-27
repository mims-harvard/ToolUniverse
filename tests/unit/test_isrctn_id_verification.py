"""Guard: ISRCTN_get_trial must return the trial whose id was requested.

ISRCTN_get_trial takes a precise ISRCTN id and resolves it by sending
``q=ISRCTN<digits>`` to the registry's *free-text* query endpoint (it also
matches titles and other fields), then reading a single trial. The API exposes
no field-scoped filter for the ISRCTN number, so the top hit for an id query is
not guaranteed to be that id's trial.

On origin/main the tool took the first ``<fullTrial>`` element blindly and
returned it labelled with the requested id, so a search that ranked a different
trial first would be reported as the requested trial (a fabricated-identity
defect). The fix selects the trial whose own ISRCTN id equals the requested id
and errors when none of the matched trials does.

The mismatch assertions below are RED on origin/main (which returns the wrong
trial as status success) and GREEN after the fix.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.isrctn_tool import ISRCTNGetTrialTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = json.loads((ROOT / "src/tooluniverse/data/isrctn_tools.json").read_text())


def _config(name):
    return next(config for config in CONFIGS if config["name"] == name)


def _full_trial(num, title):
    return (
        "<fullTrial><trial>"
        f"<isrctn>{num}</isrctn>"
        f"<trialDescription><title>{title}</title></trialDescription>"
        "</trial></fullTrial>"
    )


def _xml(*trials):
    body = "".join(trials)
    return (
        '<root xmlns="http://www.67bricks.com/isrctn" '
        f'totalCount="{len(trials)}">{body}</root>'
    )


def _run(xml, isrctn_id):
    tool = ISRCTNGetTrialTool(_config("ISRCTN_get_trial"))
    tool._query = lambda _p: xml
    return tool.run({"isrctn_id": isrctn_id})


def test_exact_id_returns_itself():
    """The requested id's own trial is returned unchanged."""
    xml = _xml(_full_trial("12336055", "CGM trial"))
    out = _run(xml, "ISRCTN12336055")
    assert out["status"] == "success"
    assert out["data"]["isrctn_id"] == "ISRCTN12336055"
    assert out["metadata"]["query_isrctn_id"] == "ISRCTN12336055"


def test_different_top_hit_is_not_returned_as_requested():
    """A different trial ranked first must NOT be returned as the requested id.

    RED on origin/main: the pre-fix tool returned this wrong trial as
    status 'success' labelled with the requested id.
    """
    # The search matched a different trial and the requested id is absent.
    xml = _xml(_full_trial("99999999", "Some unrelated trial"))
    out = _run(xml, "ISRCTN12336055")
    assert out["status"] == "error"
    # No wrong trial leaks through under a data payload.
    assert not out.get("data")
    assert out["metadata"]["returned_isrctn_ids"] == ["ISRCTN99999999"]


def test_correct_trial_selected_when_not_the_top_hit():
    """When the requested id is present but not first, it is still selected.

    RED on origin/main: the pre-fix tool returned the first (wrong) trial.
    """
    xml = _xml(
        _full_trial("99999999", "Unrelated trial ranked first"),
        _full_trial("12336055", "The requested CGM trial"),
    )
    out = _run(xml, "ISRCTN12336055")
    assert out["status"] == "success"
    assert out["data"]["isrctn_id"] == "ISRCTN12336055"
    assert out["data"]["title"] == "The requested CGM trial"


def test_no_results_reports_not_found():
    """An id with no matching trial at all is a clean not-found, not an error."""
    xml = _xml()
    out = _run(xml, "ISRCTN12336055")
    assert out["status"] == "success"
    assert out["data"] == {}
    assert "No ISRCTN trial" in out["metadata"]["note"]
