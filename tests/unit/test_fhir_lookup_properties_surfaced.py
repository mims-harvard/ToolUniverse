"""Regression test for FHIR $lookup concept properties (mocked HTTP).

The CodeSystem/$lookup response reports a concept's active/inactive flag, its
direct parent/child hierarchy links, and its attribute relationships as
repeating ``property`` parameters. The tool used to read ``inactive`` from a
top-level ``abstract`` parameter that SNOMED never sends -- so ``inactive``
came back null on every call -- and dropped the ``property`` array entirely,
losing the parent/child hierarchy under ``status: success``. These tests lock
in that the real inactive flag is read and the properties are surfaced with
truncation disclosed.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.fhir_terminology_tool import FHIRTerminologyTool

    return FHIRTerminologyTool(
        {
            "name": "t",
            "type": "FHIRTerminologyTool",
            "fields": {"operation": "lookup_code"},
        }
    )


def _prop(code, value, description=None, code_display=None, value_key="valueCode"):
    part = [
        {"name": "code", "valueCode": code},
        {"name": "value", value_key: value},
    ]
    if description is not None:
        part.append({"name": "description", "valueString": description})
    if code_display is not None:
        part.append({"name": "code-display", "valueString": code_display})
    return {"name": "property", "part": part}


# A $lookup Parameters resource shaped like tx.fhir.org's SNOMED response.
_LOOKUP = {
    "resourceType": "Parameters",
    "parameter": [
        {"name": "name", "valueString": "SNOMED CT"},
        {"name": "code", "valueCode": "22298006"},
        {"name": "system", "valueUri": "http://snomed.info/sct"},
        {"name": "version", "valueString": "http://snomed.info/sct/..."},
        {"name": "display", "valueString": "Myocardial infarction"},
        _prop("inactive", False, value_key="valueBoolean"),
        _prop("parent", "414545008", description="Ischemic heart disease"),
        _prop("child", "57054005", description="Acute myocardial infarction"),
        _prop("child", "1755008", description="Old myocardial infarction"),
        _prop(
            "116676008",
            "55641003",
            description="Infarct",
            code_display="Associated morphology",
        ),
    ],
}


def _resp(json_body, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.raise_for_status.return_value = None
    r.json.return_value = json_body
    return r


class TestLookupProperties(unittest.TestCase):
    def test_inactive_flag_read_from_property_not_abstract(self):
        tool = _tool()
        with patch(
            "tooluniverse.fhir_terminology_tool.requests.get",
            return_value=_resp(_LOOKUP),
        ):
            result = tool.run({"system": "snomed", "code": "22298006"})
        # Real inactive flag (boolean) is surfaced, not null.
        self.assertIs(result["data"]["inactive"], False)

    def test_parent_child_and_attribute_properties_surfaced(self):
        tool = _tool()
        with patch(
            "tooluniverse.fhir_terminology_tool.requests.get",
            return_value=_resp(_LOOKUP),
        ):
            result = tool.run({"system": "snomed", "code": "22298006"})
        props = result["data"]["properties"]
        by_code = {}
        for p in props:
            by_code.setdefault(p["code"], []).append(p)
        # Hierarchy links with the target concept's display.
        self.assertEqual(by_code["parent"][0]["value"], "414545008")
        self.assertEqual(by_code["parent"][0]["description"], "Ischemic heart disease")
        self.assertEqual(len(by_code["child"]), 2)
        # SNOMED attribute relationship carries its attribute name.
        self.assertEqual(
            by_code["116676008"][0]["code_display"], "Associated morphology"
        )
        self.assertEqual(result["metadata"]["total_properties"], 5)
        self.assertFalse(result["metadata"]["properties_truncated"])

    def test_properties_truncation_is_disclosed(self):
        tool = _tool()
        many = dict(_LOOKUP)
        head = [p for p in _LOOKUP["parameter"] if p.get("name") != "property"]
        children = [
            _prop("child", str(i), description=f"child {i}") for i in range(150)
        ]
        many["parameter"] = head + children
        with patch(
            "tooluniverse.fhir_terminology_tool.requests.get",
            return_value=_resp(many),
        ):
            result = tool.run({"system": "snomed", "code": "22298006"})
        meta = result["metadata"]
        self.assertEqual(meta["total_properties"], 150)
        self.assertEqual(meta["returned_properties"], 100)
        self.assertTrue(meta["properties_truncated"])
        self.assertEqual(len(result["data"]["properties"]), 100)


if __name__ == "__main__":
    unittest.main()
