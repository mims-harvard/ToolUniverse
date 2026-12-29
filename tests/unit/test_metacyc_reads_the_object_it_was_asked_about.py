"""MetaCyc answered about the curator, not about the reaction.

BioCyc serves Pathway Tools' ``ptools-xml``, which nests every related object
inside the one asked for -- the curators, their institution, the publications
cited, the taxa of a pathway's species range, the regulation entries a compound
takes part in -- and each of those carries its own ``<common-name>``,
``<synonym>`` and ``frameid``.

The wrapper read those with document-wide regular expressions, so (measured
live 2026-12-28 against websvc.biocyc.org):

* ``MetaCyc_get_reaction('RXN-14500')`` named the reaction **"SRI
  International"** -- the curator's institution, the document's first
  ``<common-name>``.
* ``MetaCyc_get_pathway('PWY-3861')`` named it **"Tracheophyta"** and listed
  ``TAX-58023``, ``tissier``, ``PUB-STOOP96``, ``EV-EXP`` and ``ORG-5886``
  among its ``reaction_ids``; its real reaction list holds four reactions.
* ``MetaCyc_get_compound('GLC')`` named glucose **"SRI International"** and
  gave "amylophosphorylase" and a bare PMID as its synonyms.
* ``ec_numbers`` was empty for every reaction BioCyc marks official, because
  ``<ec-number>EC-2.7.1.7<official>T</official></ec-number>`` does not match a
  pattern that wants the closing tag right after the text.
* substrates, products and enzymes -- which the tool's own description promises
  -- were never read at all, nor were a compound's formula, SMILES or InChI.

The fixtures below are trimmed copies of what BioCyc actually served.
"""

import os
from unittest.mock import MagicMock

import pytest

from tooluniverse.metacyc_tool import MetaCycTool

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _with_credentials(monkeypatch):
    """Supplied so these tests measure the parsing, not the account gate.

    Whether an account is needed at all is covered in test_metacyc_auth.py; the
    login request is mocked here like every other call.
    """
    monkeypatch.setitem(os.environ, "BIOCYC_EMAIL", "user@example.com")
    monkeypatch.setitem(os.environ, "BIOCYC_PASSWORD", "secret")


def _tool(name, operation):
    return MetaCycTool(
        {
            "name": name,
            "type": "MetaCycTool",
            "fields": {"operation": operation},
            "parameter": {},
        }
    )


def _resp(text):
    r = MagicMock()
    r.status_code = 200
    r.text = text
    r.url = "https://websvc.biocyc.org/getxml"
    return r


# websvc.biocyc.org/getxml?id=META:MANNKIN-RXN&detail=full, trimmed. The
# <credits> block is the curator's, and "SRI International" is the first
# <common-name> in the document.
REACTION_XML = """<?xml version="1.0" encoding="iso-8859-1"?>
<ptools-xml ptools-version='30.0'>
<metadata><num_results>1</num_results></metadata>
<Reaction ID='META:MANNKIN-RXN' orgid='META' frameid='MANNKIN-RXN' detail='full'>
<credits><created><Person ID='META:caspi' orgid='META' frameid='caspi' detail='full'>
<affiliations><Organization ID='META:SRI' orgid='META' frameid='SRI' detail='full'>
<common-name datatype='string'>SRI International</common-name></Organization></affiliations>
<common-name datatype='string'>Ron Caspi</common-name></Person></created></credits>
<left><Compound resource='getxml?META:D-mannopyranose' orgid='META' frameid='D-mannopyranose'/></left>
<left><Compound resource='getxml?META:ATP' orgid='META' frameid='ATP'/><coefficient datatype='integer'>2</coefficient></left>
<enzymatic-reaction><Enzymatic-Reaction ID='META:MANNKIN-ENZRXN' orgid='META' frameid='MANNKIN-ENZRXN' detail='low'>
<synonym datatype='string'>ATP:D-mannose 6-phosphotransferase</synonym>
<common-name datatype='string'>mannokinase</common-name>
<enzyme><Protein resource='getxml?META:EG11288-MONOMER' orgid='META' frameid='EG11288-MONOMER'/></enzyme>
</Enzymatic-Reaction></enzymatic-reaction>
<right><Compound resource='getxml?META:CPD-15979' orgid='META' frameid='CPD-15979'/></right>
<right><Compound resource='getxml?META:ADP' orgid='META' frameid='ADP'/></right>
<in-pathway><Pathway resource='getxml?META:PWY-3861' orgid='META' frameid='PWY-3861'/></in-pathway>
<reaction-direction>PHYSIOL-LEFT-TO-RIGHT</reaction-direction>
<ec-number>EC-2.7.1.7<official>T</official>
</ec-number>
<dblink><dblink-db>RHEA</dblink-db><dblink-oid>11029</dblink-oid>
<dblink-URL>http://www.rhea-db.org/reaction?id=11029</dblink-URL></dblink>
</Reaction>
</ptools-xml>
"""

# websvc.biocyc.org/getxml?id=META:PWY-3861&detail=full, trimmed. The taxon in
# <species> is the document's first <common-name> and brings its own synonyms
# and frameid.
PATHWAY_XML = """<?xml version="1.0" encoding="iso-8859-1"?>
<ptools-xml ptools-version='30.0'>
<metadata><num_results>1</num_results></metadata>
<Pathway ID='META:PWY-3861' orgid='META' frameid='PWY-3861' detail='full'>
<parent><Pathway resource='getxml?META:Mannitol-Degradation' orgid='META' frameid='Mannitol-Degradation' class='true'/></parent>
<taxonomic-range><Organism ID='META:TAX-58023' orgid='META' frameid='TAX-58023' detail='full'>
<common-name datatype='string'>Tracheophyta</common-name>
<synonym datatype='string'>vascular plants</synonym></Organism></taxonomic-range>
<credits><created><Person ID='META:tissier' orgid='META' frameid='tissier' detail='full'>
<common-name datatype='string'>Christophe Tissier</common-name></Person></created></credits>
<evidence><Evidence-Code ID='META:EV-EXP' orgid='META' frameid='EV-EXP' detail='full'>
<common-name datatype='string'>Inferred from experiment</common-name></Evidence-Code>
<Publication ID='META:PUB-STOOP96' orgid='META' frameid='PUB-STOOP96' detail='full'/></evidence>
<common-name datatype='string'>mannitol degradation II</common-name>
<comment datatype='string'>Only three hexitols occur &lt;i&gt;naturally&lt;/i&gt;.</comment>
<reaction-list><Reaction resource='getxml?META:RXN-14500' orgid='META' frameid='RXN-14500'/><Reaction resource='getxml?META:1.1.1.255-RXN' orgid='META' frameid='1.1.1.255-RXN'/><Reaction resource='getxml?META:MANNKIN-RXN' orgid='META' frameid='MANNKIN-RXN'/><Reaction resource='getxml?META:MANNPISOM-RXN' orgid='META' frameid='MANNPISOM-RXN'/></reaction-list>
</Pathway>
</ptools-xml>
"""

# websvc.biocyc.org/getxml?id=META:GLC&detail=full, trimmed. The <regulates>
# block holds enzymes whose names and synonyms are not the compound's.
COMPOUND_XML = """<?xml version="1.0" encoding="iso-8859-1"?>
<ptools-xml ptools-version='30.0'>
<metadata><num_results>1</num_results></metadata>
<Compound ID='META:GLC' orgid='META' frameid='GLC' detail='full'>
<cml><molecule id='GLC' title='beta-D-glucopyranose' formalCharge='0'>
<formula concise='C 6 H 12 O 6'/><float title='molecularWeight' units='g/mol'>180.157</float>
<string title='smiles'>C(O)[C@H]1(O[C@@H](O)[C@H](O)[C@@H](O)[C@H](O)1)</string>
</molecule></cml>
<regulates><Regulation ID='META:REG0-8440' orgid='META' frameid='REG0-8440' detail='full'>
<credits><imported-from-ecoli><Person ID='META:paley' orgid='META' frameid='paley' detail='full'>
<affiliations><Organization ID='META:SRI' orgid='META' frameid='SRI' detail='full'>
<common-name datatype='string'>SRI International</common-name></Organization></affiliations>
</Person></imported-from-ecoli></credits>
<regulated-entity><Enzymatic-Reaction ID='META:GLYCOPHOSPHORYL-ENZRXN' orgid='META' frameid='GLYCOPHOSPHORYL-ENZRXN' detail='low'>
<synonym datatype='string'>amylophosphorylase</synonym>
<common-name datatype='string'>glycogen phosphorylase</common-name>
</Enzymatic-Reaction></regulated-entity></Regulation></regulates>
<molecular-weight datatype='float'>180.157</molecular-weight>
<monoisotopic-mw datatype='float'>180.06339</monoisotopic-mw>
<inchi datatype='string'>InChI=1S/C6H12O6/c7-1-2-3(8)4(9)5(10)6(11)12-2/h2-11H,1H2</inchi>
<inchi-key datatype='string'>InChIKey=WQZGKKKJIJFFOK-VFUOTHLCSA-N</inchi-key>
<dblink><dblink-db>CHEBI</dblink-db><dblink-oid>15903</dblink-oid></dblink>
<common-name datatype='string'>&amp;beta;-D-glucopyranose</common-name>
<synonym datatype='string'>&amp;beta;-D-glucose</synonym>
</Compound>
</ptools-xml>
"""


def _run(name, operation, arguments, xml):
    tool = _tool(name, operation)
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(return_value=_resp(xml))
    result = tool.run({"operation": operation, **arguments})
    assert result["status"] == "success", result
    return result["data"]


def test_reaction_reports_its_own_name_and_its_participants():
    data = _run(
        "MetaCyc_get_reaction",
        "get_reaction",
        {"reaction_id": "MANNKIN-RXN"},
        REACTION_XML,
    )
    # The curator's institution is not the reaction's name.
    assert data["name"] != "SRI International"
    assert data["name"] is None
    assert data["ec_numbers"] == ["EC-2.7.1.7"]
    assert [s["compound_id"] for s in data["substrates"]] == [
        "D-mannopyranose",
        "ATP",
    ]
    assert data["substrates"][1]["coefficient"] == "2"
    assert [p["compound_id"] for p in data["products"]] == ["CPD-15979", "ADP"]
    assert data["enzymes"] == [
        {
            "enzymatic_reaction_id": "MANNKIN-ENZRXN",
            "name": "mannokinase",
            "protein_id": "EG11288-MONOMER",
        }
    ]
    assert data["reaction_direction"] == "PHYSIOL-LEFT-TO-RIGHT"
    assert data["in_pathway_ids"] == ["PWY-3861"]
    assert {"database": "RHEA", "id": "11029"}.items() <= data["cross_references"][
        0
    ].items()
    # Nothing from the credits block leaked in as a synonym of the reaction.
    assert data["synonyms"] == []


def test_pathway_lists_the_reactions_in_its_reaction_list_only():
    data = _run(
        "MetaCyc_get_pathway",
        "get_pathway",
        {"pathway_id": "PWY-3861"},
        PATHWAY_XML,
    )
    assert data["name"] == "mannitol degradation II"
    assert data["reaction_ids"] == [
        "RXN-14500",
        "1.1.1.255-RXN",
        "MANNKIN-RXN",
        "MANNPISOM-RXN",
    ]
    assert data["reaction_count"] == 4
    # The taxon, the curator, the evidence code and the publication are not
    # reactions of this pathway.
    for intruder in ("TAX-58023", "tissier", "EV-EXP", "PUB-STOOP96"):
        assert intruder not in data["reaction_ids"]
    # "vascular plants" is the taxon's synonym, not the pathway's.
    assert data["synonyms"] == []
    assert data["comment"] == "Only three hexitols occur naturally."
    assert data["parent_pathway_ids"] == ["Mannitol-Degradation"]


def test_compound_reports_its_own_name_structure_and_xrefs():
    data = _run(
        "MetaCyc_get_compound",
        "get_compound",
        {"compound_id": "GLC"},
        COMPOUND_XML,
    )
    assert data["name"] == "&beta;-D-glucopyranose"
    assert data["synonyms"] == ["&beta;-D-glucose"]
    assert "amylophosphorylase" not in data["synonyms"]
    assert data["formula"] == "C 6 H 12 O 6"
    assert data["molecular_weight"] == "180.157"
    assert data["monoisotopic_molecular_weight"] == "180.06339"
    assert data["smiles"].startswith("C(O)[C@H]1(O")
    assert data["inchi"].startswith("InChI=1S/C6H12O6")
    assert data["inchi_key"].endswith("WQZGKKKJIJFFOK-VFUOTHLCSA-N")
    assert {"database": "CHEBI", "id": "15903"}.items() <= data["cross_references"][
        0
    ].items()


def test_the_pathway_search_uses_the_operator_biovelo_accepts():
    """`~` is rejected and the leading `=` of params={"": q} is read as syntax."""
    tool = _tool("MetaCyc_search_pathways", "search_pathways")
    hits = (
        "<?xml version='1.0'?><ptools-xml>"
        "<Pathway frameid='GLYCOLYSIS'><common-name>glycolysis I</common-name></Pathway>"
        "</ptools-xml>"
    )
    response = _resp(hits)
    response.url = "https://websvc.biocyc.org/xmlquery"
    asked = []

    def get(url, **_kwargs):
        asked.append(url)
        return response

    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = get
    result = tool.run({"operation": "search_pathways", "query": "glycolysis"})

    assert result["status"] == "success", result
    assert result["data"]["results"] == [
        {"pathway_id": "GLYCOLYSIS", "name": "glycolysis I"}
    ]
    assert len(asked) == 1
    # The query is the query string, with no "=" in front of it, and uses `~=`.
    query_string = asked[0].split("?", 1)[1]
    assert not query_string.startswith("=")
    assert "~%3D" in query_string


def test_a_rejected_query_is_not_reported_as_an_empty_database():
    tool = _tool("MetaCyc_search_pathways", "search_pathways")
    rejected = _resp(
        "<?xml version='1.0'?><ptools-xml><metadata><num_results>0</num_results>"
        "<error>badly placed dyadic operator =</error></metadata></ptools-xml>"
    )
    rejected.url = "https://websvc.biocyc.org/xmlquery"
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(return_value=rejected)

    result = tool.run({"operation": "search_pathways", "query": "glycolysis"})

    assert result["status"] == "error"
    assert "badly placed dyadic operator" in result["error"]


# BioCyc failing is not MetaCyc lacking the object ---------------------- #
#
# Measured live on 2026-12-29: anonymous reads of websvc.biocyc.org that had
# answered HTTP 200 minutes earlier were answering 307 to
# /account-required.shtml, so whether BioCyc serves an anonymous read is not a
# stable property of the service. Everything that was not XML -- a 500, a
# maintenance page, a proxy error -- came back as "Pathway not found", which
# tells the caller the object does not exist in MetaCyc.


def _failing(status_code, text, url="https://websvc.biocyc.org/getxml"):
    r = MagicMock()
    r.status_code = status_code
    r.text = text
    r.url = url
    return r


@pytest.mark.parametrize(
    "response,expected",
    [
        (_failing(500, "<html>Internal Server Error</html>"), "HTTP 500"),
        (_failing(200, "<html>Scheduled maintenance</html>"), "not XML"),
        (_failing(503, ""), "HTTP 503"),
    ],
)
def test_a_failing_biocyc_is_not_reported_as_an_object_that_does_not_exist(
    response, expected
):
    tool = _tool("MetaCyc_get_pathway", "get_pathway")
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(return_value=response)

    result = tool.run({"operation": "get_pathway", "pathway_id": "PWY-3861"})

    assert result["status"] == "error"
    assert "not found" not in result["error"], result["error"]
    assert expected in result["error"]
    assert "not MetaCyc answering that there is no such record" in result["error"]


def test_an_object_biocyc_really_has_no_record_of_is_still_not_found():
    """The separation must not swallow a genuine absence."""
    tool = _tool("MetaCyc_get_reaction", "get_reaction")
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(
        return_value=_resp('<?xml version="1.0"?><ptools-xml></ptools-xml>')
    )

    result = tool.run({"operation": "get_reaction", "reaction_id": "NO-SUCH-RXN"})

    assert result["status"] == "error"
    assert "not found" in result["error"]


def test_the_account_wall_is_reported_as_biocycs_own_refusal():
    """BioCyc answers 307 to /account-required.shtml; requests lands there."""
    tool = _tool("MetaCyc_get_compound", "get_compound")
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(
        return_value=_failing(
            200,
            "<html>account required</html>",
            "https://websvc.biocyc.org/account-required.shtml?redirect=...",
        )
    )

    result = tool.run({"operation": "get_compound", "compound_id": "GLC"})

    assert result["status"] == "error"
    assert "not found" not in result["error"]
    assert "BIOCYC_EMAIL" in result["error"]


def test_an_outage_during_a_search_does_not_ask_for_an_account_that_would_not_help():
    """The search path reported every failure as the account wall.

    A 500 or a maintenance page came back as "Set BIOCYC_EMAIL and
    BIOCYC_PASSWORD", which sends the caller to register for an account that
    would not have fixed anything.
    """
    tool = _tool("MetaCyc_search_pathways", "search_pathways")
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(
        return_value=_failing(
            500, "<html>err</html>", "https://websvc.biocyc.org/xmlquery"
        )
    )

    result = tool.run({"operation": "search_pathways", "query": "glycolysis"})

    assert result["status"] == "error"
    assert "BIOCYC_EMAIL" not in result["error"], result["error"]
    assert "HTTP 500" in result["error"]


def test_the_search_still_names_the_account_wall_when_that_is_what_happened():
    tool = _tool("MetaCyc_search_pathways", "search_pathways")
    tool.session.post = MagicMock(return_value=_resp(""))
    tool.session.get = MagicMock(
        return_value=_failing(
            200,
            "<html>account required</html>",
            "https://websvc.biocyc.org/account-required.shtml?redirect=...",
        )
    )

    result = tool.run({"operation": "search_pathways", "query": "glycolysis"})

    assert result["status"] == "error"
    assert "BIOCYC_EMAIL" in result["error"]
