"""A brand name a database does not file under must not read as 'nothing known'."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

import tooluniverse.generic_drug_name as generic
from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit
DATA = Path(__file__).parents[2] / "src/tooluniverse/data"
TOOLS = [
    tool
    for path in DATA.glob("*_tools.json")
    for tool in json.loads(path.read_text(encoding="utf-8"))
    if isinstance(tool, dict) and (tool.get("fields") or {}).get("drug_name_params")
]


class _Source:
    """A database that files clopidogrel under that name only."""

    tool_config = {"fields": {"drug_name_params": ["drug", "drug_name"]}}

    def __init__(self, empty=None):
        self.asked = []
        self.empty = {"status": "success", "data": []} if empty is None else empty

    @generic.retry_with_generic_name
    def run(self, arguments):
        value = arguments.get("drug") or arguments.get("drug_name")
        self.asked.append(value)
        if value in ("clopidogrel", ["clopidogrel"]):
            return {"status": "success", "data": [{"gene": "CYP2C19"}]}
        return self.empty


def _names(*names):
    return patch.object(generic, "ingredient_names", return_value=list(names))


@pytest.mark.parametrize(
    "empty",
    [
        {"status": "success", "data": []},
        {"status": "success", "data": {"results": [], "count": 0}},
        {"status": "success", "data": {"drugs": {"nodes": []}}},
        {"status": "error", "error": "No CPIC guideline found for drug 'Plavix'."},
        {"status": "error", "error": "Drug not found in FDA approvals database"},
    ],
)
def test_an_empty_answer_is_asked_again_by_generic_name(empty):
    """The answer says which name it is for."""
    source = _Source(empty)
    with _names("clopidogrel"):
        result = source.run({"drug_name": "Plavix"})
    assert source.asked == ["Plavix", "clopidogrel"]
    assert result["data"] == [{"gene": "CYP2C19"}]
    assert result["name_resolution"]["asked_for"] == "Plavix"
    assert result["name_resolution"]["searched_for"] == "clopidogrel"


NOT_FOUND = {"status": "error", "error": "No CPIC guideline found for 'Coumadin'."}


@pytest.mark.parametrize(
    "second",
    [
        # What CPIC answers for warfarin: a guideline without a table, and why.
        {"status": "success", "data": {"recommendations": [], "note": "algorithm"}},
        # And for erythromycin: a known drug without a guideline.
        {"status": "error", "error": "CPIC lists 'warfarin' but has no guideline"},
        {"status": "error", "error": "CPIC API error: timeout"},
    ],
)
def test_what_is_said_about_the_generic_name_is_passed_on(second):
    """'No guideline found' would be wrong once the drug is known, or unanswered."""

    class Source:
        tool_config = _Source.tool_config

        @generic.retry_with_generic_name
        def run(self, arguments):
            return second if arguments["drug"] == "warfarin" else NOT_FOUND

    with _names("warfarin"):
        result = Source().run({"drug": "Coumadin"})
    assert {k: v for k, v in result.items() if k != "name_resolution"} == second
    assert result["name_resolution"]["searched_for"] == "warfarin"


def test_a_list_of_one_name_stays_a_list():
    """DGIdb takes a list."""
    source = _Source()
    with _names("clopidogrel"):
        source.run({"drug": ["Plavix"]})
    assert source.asked == [["Plavix"], ["clopidogrel"]]


@pytest.mark.parametrize(
    "names", [(), ("sulfamethoxazole", "trimethoprim"), ("plavix",), ("other",)]
)
def test_otherwise_the_first_answer_stands(names):
    """Unknown names, combinations, the same name, and a generic also missing."""
    source = _Source()
    with _names(*names):
        assert source.run({"drug": "Plavix"}) == source.empty


@pytest.mark.parametrize(
    "answer",
    [
        {"status": "success", "data": [{"x": 1}]},
        {"status": "error", "error": "CPIC API error: timeout"},
    ],
)
def test_an_answer_or_a_failure_costs_no_lookup(answer):
    """RxNorm is only asked when the database had nothing."""
    with _names("clopidogrel") as lookup:
        assert _Source(answer).run({"drug": "Plavix"}) == answer
    lookup.assert_not_called()


def test_past_the_last_page_no_other_name_is_searched():
    """The name is listed; only this page of it is empty."""

    class Source:
        tool_config = _Source.tool_config

        @generic.retry_with_generic_name
        def run(self, arguments):
            rows = [] if arguments["offset"] else [{"x": 1}]
            return {"status": "success", "data": rows}

    with _names("acetaminophen") as lookup:
        assert Source().run({"drug": "Tylenol", "offset": 50})["data"] == []
    lookup.assert_not_called()


def test_a_later_page_of_the_generic_name_is_reached():
    """The caller follows next_offset with the name it first asked for."""
    source = _Source()
    with _names("clopidogrel"):
        result = source.run({"drug": "Plavix", "offset": 5})
    assert source.asked == ["Plavix", "Plavix", "clopidogrel"]
    assert result["data"] == [{"gene": "CYP2C19"}]


# What rxnav.nlm.nih.gov answered on 26 December 2026 (only the fields that are
# read): first the id of the name, then what is related to it.
RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures/rxnorm_drug_names.json").read_text()
)


@pytest.fixture(autouse=True)
def _nothing_remembered(monkeypatch):
    monkeypatch.setattr(generic, "_known", {}, raising=False)
    monkeypatch.setattr(generic, "_no_answer_until", 0.0, raising=False)


def _reply(content, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(content).encode()
    return response


class _Web:
    """Stands in for every request: RxNorm as recorded, and one database."""

    def __init__(self, rxnorm=None, database=None):
        self.asked = []
        self.rxnorm = rxnorm
        self.database = database

    def request(self, session, method, url, params=None, **kwargs):
        self.asked.append((url, params, kwargs.get("timeout")))
        if "rxnav" not in url:
            return self.database(params["name"])
        if "name" in params:
            self.name, self.left = params["name"], list(RECORDED[params["name"]])
        if self.rxnorm is None:
            return _reply(self.left.pop(0))
        return self.rxnorm(self.name)


@pytest.fixture
def web(monkeypatch):
    def use(**answers):
        web = _Web(**answers)
        monkeypatch.setattr(
            requests.Session, "request", lambda *a, **k: web.request(*a, **k)
        )
        return web

    return use


SAME = """
Plavix clopidogrel | Celexa citalopram | Benicar olmesartan | Diovan valsartan
Vyvanse lisdexamfetamine | Kanjinti trastuzumab | Lantus insulin glargine
Humalog insulin lispro | Synthroid levothyroxine | Valtrex valacyclovir
Toprol metoprolol | Lipitor atorvastatin | Crestor rosuvastatin | Zocor simvastatin
Norvasc amlodipine | Zestril lisinopril | Cozaar losartan | Lasix furosemide
Coumadin warfarin | Eliquis apixaban | Xarelto rivaroxaban | Glucophage metformin
Januvia sitagliptin | Farxiga dapagliflozin | Ozempic semaglutide
Zoloft sertraline | Prozac fluoxetine | Paxil paroxetine | Lexapro escitalopram
Effexor venlafaxine | Abilify aripiprazole | Seroquel quetiapine | Xanax alprazolam
Neurontin gabapentin | Dilantin phenytoin | Nexium esomeprazole | Zantac ranitidine
Singulair montelukast | Tylenol acetaminophen | Aleve naproxen | Gleevec imatinib
Herceptin trastuzumab | Humira adalimumab | Fosamax alendronate | Boniva ibandronate
Viread tenofovir disoproxil | Mekinist trametinib | Promacta eltrombopag
Flonase fluticasone | Depo-Provera medroxyprogesterone | Genotropin somatropin
Forteo teriparatide | Tricor fenofibrate | Eylea aflibercept | Depakote valproate
Alli orlistat | paracetamol acetaminophen | salbutamol albuterol
omeprazol omeprazole | 5-FU fluorouracil | dotatate dotatate
trastuzumab trastuzumab | Adcetris brentuximab vedotin
"""
OTHER = """
Kadcyla trastuzumab emtansine | Enhertu trastuzumab deruxtecan
Padcev enfortumab vedotin | Trodelvy sacituzumab govitecan
Lutathera lutetium Lu 177 dotatate | Azedra iobenguane I-131
Quadramet samarium Sm153 | I-125 iodine-125 | strontium-89 strontium-89
Recorlev levoketoconazole | Yorvipath palopegteriparatide
Trilipix fenofibric acid | Horizant gabapentin enacarbil
Doxil doxorubicin hydrochloride liposome | Botox onabotulinumtoxinA
Kenalog triamcinolone acetonide | Granix tbo-filgrastim
"""


def _pairs(text):
    names = [pair.split(None, 1) for pair in text.replace("\n", "|").split("|")]
    return [tuple(part.strip() for part in name) for name in names if name]


@pytest.mark.parametrize("name, drug", _pairs(SAME))
def test_a_salt_or_a_biosimilar_is_searched_by_its_ingredient(web, name, drug):
    web()
    assert generic.ingredient_names(name) == [drug]


@pytest.mark.parametrize(
    "name, drug",
    _pairs(OTHER)
    + [
        ("gallium Ga-68 dotatate", "dotatate gallium ga-68"),
        ("copper Cu 64 dotatate", "copper oxodotreotide CU-64"),
        ("technetium Tc 99m medronate", "technetium Tc 99m medronate"),
        ("Bicillin L-A", "penicillin G benzathine"),
    ],
)
def test_what_is_made_from_an_ingredient_is_not_that_ingredient(web, name, drug):
    """Recorlev is not ketoconazole, nor a Ga-68 tracer the therapy Lutathera."""
    web()
    assert generic.ingredient_names(name) == [drug]


@pytest.mark.parametrize("name", ["Augmentin", "Bactrim", "Breztri", "Vyalev"])
def test_a_combination_stays_one(web, name):
    """Breztri has one ingredient under another name (glycopyrrolate)."""
    web()
    assert len(generic.ingredient_names(name)) > 1


@pytest.mark.parametrize("name", ["MET", "Met", "HGF", "SHH", "TMP", "MAL", "Plavx"])
def test_a_gene_symbol_or_an_ambiguous_name_is_not_a_drug(web, name):
    """RxNorm takes MET for methionine, HGF for interleukin-6, SHH for vorinostat."""
    web()
    assert generic.ingredient_names(name) == []


@pytest.mark.parametrize("reply", [None, [], {}, "text", {"idGroup": None}])
def test_a_reply_of_another_shape_gives_no_other_name(web, reply):
    """It must not turn 'nothing found' into a failure of the tool."""
    web(rxnorm=lambda name: _reply(reply))
    source = _Source()
    assert source.run({"drug": "Plavix"}) == source.empty


def _hangs(name):
    raise requests.ReadTimeout("no answer")


@pytest.mark.parametrize("rxnorm", [_hangs, lambda name: _reply({}, status=503)])
def test_an_unanswered_check_is_said_and_not_repeated(web, rxnorm):
    """The empty answer stands, but not as proof that nothing is listed."""
    net = web(rxnorm=rxnorm)
    result = _Source().run({"drug": "Plavix"})
    assert result["status"] == "success" and result["data"] == []
    assert result["name_resolution"]["searched_for"] == "Plavix"
    assert "could not be checked" in result["name_resolution"]["note"]
    assert "could not be checked" in str(_Source().run({"drug": "Celexa"}))
    assert len(net.asked) == 1  # neither tried again nor asked for the next name


def test_the_check_has_a_limit_of_a_few_seconds(web):
    """Connecting and reading, for both questions."""
    net = web()
    generic.ingredient_names("Plavix")
    assert len(net.asked) == 2
    assert all(sum(timeout) <= 6 for _, _, timeout in net.asked)


def test_a_name_is_asked_once(web):
    """The next tool that finds nothing for it uses the same answer."""
    net = web()
    for _ in range(3):
        assert generic.ingredient_names("Plavix") == ["clopidogrel"]
    assert len(net.asked) == 2


@pytest.mark.parametrize(
    "asked, listed, found",
    [
        ("Plavix", "clopidogrel", True),
        ("Kadcyla", "trastuzumab emtansine", True),
        ("Recorlev", "ketoconazole", False),
        ("MET", "methionine", False),
    ],
)
def test_through_a_real_tool(web, asked, listed, found):
    """PharmGKB answers 404 for a name it does not list."""
    web(
        database=lambda name: _reply({"data": [{"id": "PA1", "name": name}]})
        if name == listed
        else _reply({}, status=404)
    )
    config = next(tool for tool in TOOLS if tool["name"] == "PharmGKB_search_drugs")
    result = get_tool_class_lazy(config["type"])(config).run({"query": asked})
    assert result["status"] == "success"
    assert result["data"] == ([{"id": "PA1", "name": listed}] if found else [])
    assert ("name_resolution" in result) is found
    if found:
        assert result["name_resolution"]["searched_for"] == listed


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool["name"])
def test_every_tool_that_lists_drug_names_uses_the_retry(tool):
    """The config key does nothing unless run() is decorated."""
    assert set(tool["fields"]["drug_name_params"]) <= set(
        tool["parameter"]["properties"]
    )
    assert hasattr(get_tool_class_lazy(tool["type"]).run, "__wrapped__")


def test_the_tools_are_listed():
    """Guards the parametrised test above against finding nothing."""
    assert len(TOOLS) == 17
