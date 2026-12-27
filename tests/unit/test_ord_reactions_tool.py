"""Open Reaction Database (ORD) tools.

Covers operation dispatch, the /search query construction (role routing,
name vs smiles, limit bounds), and error paths with mocks (no live
open-reaction-database.org calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.ord_reactions_tool import ORDReactionsTool

    return ORDReactionsTool(
        {
            "name": f"ORD_{operation}",
            "type": "ORDReactionsTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code, json_body):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.text = ""
    r.raise_for_status = MagicMock()
    return r


class TestListDatasets(unittest.TestCase):
    def test_lists_datasets(self):
        tool = _make_tool("list_datasets")
        body = [
            {
                "dataset_id": "ord_dataset-abc",
                "name": "Heck",
                "description": "",
                "reactions": 96,
            },
        ]
        with patch("tooluniverse.ord_reactions_tool.requests.get") as get:
            get.return_value = _resp(200, body)
            result = tool.run({})

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["count"], 1)
        self.assertEqual(result["data"]["datasets"][0]["dataset_id"], "ord_dataset-abc")
        self.assertTrue(get.call_args.args[0].endswith("/datasets"))

    def test_http_error_returns_error_dict(self):
        tool = _make_tool("list_datasets")
        err_resp = _resp(500, {})
        import requests

        err_resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
            response=MagicMock(status_code=500)
        )
        with patch("tooluniverse.ord_reactions_tool.requests.get") as get:
            get.return_value = err_resp
            result = tool.run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("500", result["error"])


class TestFindReactionsByCompound(unittest.TestCase):
    def test_requires_name_or_smiles(self):
        result = _make_tool("find_reactions_by_compound").run({"role": "CATALYST"})
        self.assertEqual(result["status"], "error")
        self.assertIn("name", result["error"])

    def test_rejects_both_name_and_smiles(self):
        result = _make_tool("find_reactions_by_compound").run(
            {"name": "x", "smiles": "C"}
        )
        self.assertEqual(result["status"], "error")

    def test_rejects_unknown_role(self):
        result = _make_tool("find_reactions_by_compound").run(
            {"name": "x", "role": "BOGUS"}
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("BOGUS", result["error"])

    def test_rejects_out_of_range_limit(self):
        result = _make_tool("find_reactions_by_compound").run(
            {"name": "x", "limit": 9999}
        )
        self.assertEqual(result["status"], "error")

    def test_input_role_builds_and_query_with_role_clause(self):
        tool = _make_tool("find_reactions_by_compound")
        body = {
            "kind": "reactions",
            "reaction_ids": ["ord-1", "ord-2"],
            "truncated": False,
        }
        with patch("tooluniverse.ord_reactions_tool.requests.post") as post:
            post.return_value = _resp(200, body)
            result = tool.run(
                {"name": "palladium acetate", "role": "catalyst", "limit": 5}
            )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(result["data"]["reaction_ids"], ["ord-1", "ord-2"])
        self.assertFalse(result["data"]["truncated"])
        sent = post.call_args.kwargs["json"]["query"]
        self.assertEqual(sent["limit"], 5)
        where = sent["where"]
        self.assertEqual(where["op"], "exists")
        self.assertEqual(where["path"], "inputs.components")
        # role is uppercased and present as an eq clause alongside same_compound
        clauses = where["where"]["clauses"]
        role_clause = next(c for c in clauses if c["op"] == "eq")
        self.assertEqual(role_clause["value"]["literal"], "CATALYST")
        sc = next(c for c in clauses if c["op"] == "same_compound")
        self.assertEqual(sc["compound"], "palladium acetate")
        self.assertIsNone(sc["smiles"])

    def test_product_role_routes_to_outcomes_and_smiles(self):
        tool = _make_tool("find_reactions_by_compound")
        body = {"kind": "reactions", "reaction_ids": ["ord-9"], "truncated": True}
        with patch("tooluniverse.ord_reactions_tool.requests.post") as post:
            post.return_value = _resp(200, body)
            result = tool.run({"smiles": "CC(=O)Oc1ccccc1C(=O)O", "role": "PRODUCT"})

        self.assertEqual(result["status"], "success")
        self.assertTrue(result["data"]["truncated"])
        where = post.call_args.kwargs["json"]["query"]["where"]
        self.assertEqual(where["path"], "outcomes.products")
        self.assertEqual(where["where"]["op"], "same_compound")
        self.assertEqual(where["where"]["smiles"], "CC(=O)Oc1ccccc1C(=O)O")
        self.assertIsNone(where["where"]["compound"])

    def test_no_role_searches_any_input_component(self):
        tool = _make_tool("find_reactions_by_compound")
        with patch("tooluniverse.ord_reactions_tool.requests.post") as post:
            post.return_value = _resp(200, {"reaction_ids": [], "truncated": False})
            tool.run({"name": "water"})
        where = post.call_args.kwargs["json"]["query"]["where"]
        self.assertEqual(where["path"], "inputs.components")
        self.assertEqual(where["where"]["op"], "same_compound")

    def test_422_surfaces_detail(self):
        tool = _make_tool("find_reactions_by_compound")
        resp = _resp(422, {"detail": "bad path"})
        with patch("tooluniverse.ord_reactions_tool.requests.post") as post:
            post.return_value = resp
            result = tool.run({"name": "x"})
        self.assertEqual(result["status"], "error")
        self.assertIn("bad path", result["error"])

    def test_timeout_returns_error_dict(self):
        import requests

        tool = _make_tool("find_reactions_by_compound")
        with patch("tooluniverse.ord_reactions_tool.requests.post") as post:
            post.side_effect = requests.exceptions.Timeout()
            result = tool.run({"name": "x"})
        self.assertEqual(result["status"], "error")
        self.assertIn("Timeout", result["error"])


class TestDispatch(unittest.TestCase):
    def test_unknown_operation(self):
        tool = _make_tool("list_datasets")
        result = tool.run({"operation": "nope"})
        self.assertEqual(result["status"], "error")
        self.assertIn("Unknown operation", result["error"])


if __name__ == "__main__":
    unittest.main()
