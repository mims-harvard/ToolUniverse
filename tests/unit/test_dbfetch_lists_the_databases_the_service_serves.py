"""Regression tests for the Dbfetch list tools (mocked HTTP).

``dbfetch_list_databases`` and ``dbfetch_list_formats`` used to return a
hand-written static string -- ~15 database names and six format names -- while
their descriptions claimed "the API endpoint for listing is web-only". Both
claims were wrong: Dbfetch serves a machine-readable metadata document at
``/dbfetch.databases`` naming 68 databases with the exact formats each accepts,
and the static lists were both incomplete (uniparc, uniref100, the IPD/ENA
families were missing) and factually wrong (they offered ``embl``/``genbank``
for uniprotkb, formats Dbfetch rejects). The fix reads the live document.

These tests mock that document so they are deterministic; the point is that the
tools now PARSE it instead of fabricating a list. On the pre-fix code the
network response is never fetched and the returned dict has no ``databases``
key, so every assertion here fails -- the guard is red on origin/main.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_NS = 'xmlns="http://www.ebi.ac.uk/Tools/dbfetch/schema/DbfetchInformation"'

# A trimmed but structurally faithful databaseInfoList: three databases, with
# uniprotkb carrying its real format set (default/fasta/uniprot, and crucially
# NOT embl/genbank) and a swissprot alias.
_FIXTURE = f"""<?xml version="1.0" encoding="UTF-8" ?>
<databaseInfoList {_NS}>
  <databaseInfo>
    <name>uniprotkb</name>
    <displayName>UniProtKB</displayName>
    <description>The UniProt Knowledgebase.</description>
    <defaultFormat>uniprot</defaultFormat>
    <aliasList>
      <alias>swissprot</alias>
      <alias>trembl</alias>
    </aliasList>
    <formatInfoList>
      <formatInfo><name>default</name></formatInfo>
      <formatInfo><name>fasta</name></formatInfo>
      <formatInfo><name>uniprot</name></formatInfo>
      <formatInfo><name>seqxml</name></formatInfo>
    </formatInfoList>
  </databaseInfo>
  <databaseInfo>
    <name>uniparc</name>
    <displayName>UniParc</displayName>
    <description>The UniProt Archive.</description>
    <defaultFormat>fasta</defaultFormat>
    <aliasList></aliasList>
    <formatInfoList>
      <formatInfo><name>default</name></formatInfo>
      <formatInfo><name>fasta</name></formatInfo>
    </formatInfoList>
  </databaseInfo>
  <databaseInfo>
    <name>uniref100</name>
    <displayName>UniRef100</displayName>
    <description>UniRef 100% identity clusters.</description>
    <defaultFormat>fasta</defaultFormat>
    <aliasList></aliasList>
    <formatInfoList>
      <formatInfo><name>default</name></formatInfo>
      <formatInfo><name>fasta</name></formatInfo>
    </formatInfoList>
  </databaseInfo>
</databaseInfoList>
"""


def _tool(name):
    from tooluniverse.dbfetch_tool import DbfetchRESTTool

    return DbfetchRESTTool({"name": name, "type": "DbfetchRESTTool", "fields": {}})


def _resp(text):
    r = MagicMock()
    r.text = text
    r.status_code = 200
    r.raise_for_status.return_value = None
    return r


class TestDbfetchListDatabases(unittest.TestCase):
    def test_returns_every_served_database_with_its_formats(self):
        tool = _tool("dbfetch_list_databases")
        with patch.object(tool.session, "get", return_value=_resp(_FIXTURE)):
            out = tool.run({})
        self.assertEqual(out["status"], "success")
        names = {d["name"] for d in out["databases"]}
        # Databases the old static list left out entirely.
        self.assertIn("uniparc", names)
        self.assertIn("uniref100", names)
        self.assertEqual(out["count"], len(out["databases"]))
        upk = next(d for d in out["databases"] if d["name"] == "uniprotkb")
        self.assertEqual(upk["default_format"], "uniprot")
        self.assertIn("uniprot", upk["formats"])
        # The old static list fabricated these formats for uniprotkb.
        self.assertNotIn("genbank", upk["formats"])
        self.assertNotIn("embl", upk["formats"])

    def test_reads_the_live_endpoint(self):
        """The tool must fetch dbfetch.databases, not return a canned string."""
        tool = _tool("dbfetch_list_databases")
        with patch.object(tool.session, "get", return_value=_resp(_FIXTURE)) as get:
            tool.run({})
        get.assert_called_once()
        self.assertIn("dbfetch.databases", get.call_args.args[0])


class TestDbfetchListFormats(unittest.TestCase):
    def test_reports_the_formats_the_database_actually_accepts(self):
        tool = _tool("dbfetch_list_formats")
        with patch.object(tool.session, "get", return_value=_resp(_FIXTURE)):
            out = tool.run({"db": "uniprotkb"})
        self.assertEqual(out["status"], "success")
        self.assertEqual(out["db"], "uniprotkb")
        self.assertIn("uniprot", out["formats"])
        self.assertNotIn("genbank", out["formats"])
        self.assertNotIn("embl", out["formats"])
        self.assertEqual(out["count"], len(out["formats"]))

    def test_resolves_an_alias(self):
        tool = _tool("dbfetch_list_formats")
        with patch.object(tool.session, "get", return_value=_resp(_FIXTURE)):
            out = tool.run({"db": "swissprot"})
        self.assertEqual(out["status"], "success")
        self.assertEqual(out["db"], "uniprotkb")

    def test_unknown_database_errors_and_lists_choices(self):
        tool = _tool("dbfetch_list_formats")
        with patch.object(tool.session, "get", return_value=_resp(_FIXTURE)):
            out = tool.run({"db": "not_a_db"})
        self.assertEqual(out["status"], "error")
        self.assertIn("uniprotkb", out["error"])


if __name__ == "__main__":
    unittest.main()
