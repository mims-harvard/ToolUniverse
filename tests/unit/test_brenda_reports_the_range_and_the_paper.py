"""BRENDA values arrived with no range and no paper, and no Ki at all.

Every value-bearing response type in BRENDA's own WSDL
(https://www.brenda-enzymes.org/soap/brenda_zeep.wsdl, fetched 2026-12-28)
carries ``literature`` -- the references the number was measured in -- and a
``*Maximum`` field, the upper bound of a reported range:

    kmValueObject    literature, substrate, kmValue, kmValueMaximum,
                     commentary, organism, ecNumber, ligandStructureId
    turnoverNumber   literature, substrate, turnoverNumberMaximum, commentary,
                     organism, turnoverNumber, ecNumber, ligandStructureId
    inhibitor        literature, inhibitor, commentary, organism, ecNumber,
                     ligandStructureId          <- no value field at all
    kiValue          kiValueMaximum, literature, kiValue, commentary,
                     inhibitor, organism, ecNumber, ligandStructureId

The wrapper read value, substrate, organism and commentary, so "Km 0.5 - 2.3
mM" reached the caller as a flat "0.5" and every number arrived with no
citation.

``BRENDA_get_inhibitors`` promised "Ki (inhibition constant) values in mM" and
called only ``getInhibitors``, whose response has no value field: the reply
answered which compounds inhibit the enzyme and silently dropped how strongly.
Ki lives behind ``getKiValue``, which was never called.

``BRENDA_get_enzyme_info`` promised "enzyme name, systematic name, and
catalyzed reaction" and called only ``getSystematicName``: BRENDA serves the
other two through ``getRecommendedName`` and ``getReaction``.

BRENDA's SOAP service needs an account, so these use recorded responses in the
shape zeep returns rather than live calls.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.brenda_tool import BRENDATool

pytestmark = pytest.mark.unit


class _Row:
    """A zeep response object: attributes, read by _parse_rows via __dict__."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


def _tool(operation):
    return BRENDATool(
        {
            "name": f"BRENDA_{operation}",
            "type": "BRENDATool",
            "fields": {"operation": operation},
            "parameter": {
                "properties": {"operation": {"const": operation}},
                "required": [],
            },
        }
    )


@pytest.fixture(autouse=True)
def _credentials(monkeypatch):
    monkeypatch.setenv("BRENDA_EMAIL", "user@example.org")
    monkeypatch.setenv("BRENDA_PASSWORD", "secret")


def _client(**operations):
    client = MagicMock()
    client.service = MagicMock()
    for name, value in operations.items():
        setattr(client.service, name, MagicMock(return_value=value))
    return client


def _run(operation, arguments, client):
    tool = _tool(operation)
    with patch("tooluniverse.brenda_tool._get_client", return_value=client):
        result = tool.run({"operation": operation, **arguments})
    assert result["status"] == "success", result
    return result


def test_a_km_range_keeps_its_upper_bound_and_its_references():
    client = _client(
        getKmValue=[
            _Row(
                kmValue="0.5",
                kmValueMaximum="2.3",
                substrate="ethanol",
                organism="Homo sapiens",
                commentary="pH 7.4, 25C",
                ecNumber="1.1.1.1",
                ligandStructureId=1234,
                literature=[285045, 7011375],
            )
        ]
    )
    result = _run("get_km", {"ec_number": "1.1.1.1"}, client)

    row = result["data"]["km_values"][0]
    assert row["km_value"] == "0.5"
    assert row["km_value_maximum"] == "2.3"
    assert row["literature"] == ["285045", "7011375"]
    assert row["ligand_structure_id"] == 1234
    assert "not PubMed ids" in result["metadata"]["literature_note"]


def test_a_single_km_reports_no_upper_bound_rather_than_a_fake_one():
    client = _client(
        getKmValue=[
            _Row(
                kmValue="0.5",
                kmValueMaximum=None,
                substrate="ethanol",
                organism="Homo sapiens",
                commentary="",
                literature=None,
            )
        ]
    )
    row = _run("get_km", {"ec_number": "1.1.1.1"}, client)["data"]["km_values"][0]
    assert row["km_value_maximum"] is None
    assert row["literature"] == []


def test_a_kcat_range_keeps_its_upper_bound_and_its_references():
    client = _client(
        getTurnoverNumber=[
            _Row(
                turnoverNumber="17",
                turnoverNumberMaximum="42",
                substrate="1-pentanol",
                organism="Saimiri sciureus",
                commentary="liver",
                literature=[7011375],
            )
        ]
    )
    row = _run("get_kcat", {"ec_number": "1.1.1.1"}, client)["data"]["kcat_values"][0]
    assert row["kcat_value"] == "17"
    assert row["kcat_value_maximum"] == "42"
    assert row["literature"] == ["7011375"]


def test_inhibitors_come_with_the_ki_table_the_description_promises():
    client = _client(
        getInhibitors=[
            _Row(
                inhibitor="4-methylpyrazole",
                organism="Homo sapiens",
                commentary="competitive",
                literature=[285045],
            )
        ],
        getKiValue=[
            _Row(
                inhibitor="4-methylpyrazole",
                kiValue="0.0001",
                kiValueMaximum="0.0004",
                organism="Homo sapiens",
                commentary="competitive",
                literature=[285045],
            )
        ],
    )
    result = _run("get_inhibitors", {"ec_number": "1.1.1.1"}, client)

    data = result["data"]
    assert data["inhibitors"][0]["inhibitor"] == "4-methylpyrazole"
    assert data["inhibitors"][0]["literature"] == ["285045"]
    assert data["ki_count"] == 1
    ki = data["ki_values"][0]
    assert ki["ki_value"] == "0.0001"
    assert ki["ki_value_maximum"] == "0.0004"
    assert ki["inhibitor"] == "4-methylpyrazole"
    assert result["metadata"]["ki_unit"] == "mM"
    client.service.getKiValue.assert_called_once()


def test_a_failed_ki_lookup_is_not_reported_as_no_ki_data():
    client = _client(
        getInhibitors=[_Row(inhibitor="4-methylpyrazole", organism="", commentary="")]
    )
    client.service.getKiValue = MagicMock(side_effect=RuntimeError("socket closed"))
    result = _run("get_inhibitors", {"ec_number": "1.1.1.1"}, client)

    assert result["data"]["ki_values"] == []
    assert "socket closed" in result["metadata"]["ki_error"]
    assert "not because BRENDA records none" in result["metadata"]["ki_error"]


def test_enzyme_info_asks_for_the_name_and_the_reaction_too():
    client = _client(
        getSystematicName=[],
        getRecommendedName=[
            _Row(
                recommendedName="alcohol dehydrogenase",
                goNumber="GO:0004022",
                ecNumber="1.1.1.1",
            )
        ],
        getReaction=[
            _Row(
                reaction="a primary alcohol + NAD+ = an aldehyde + NADH + H+",
                organism="Homo sapiens",
                commentary="",
                literature=[285045],
                ecNumber="1.1.1.1",
            )
        ],
    )
    result = _run("get_enzyme_info", {"ec_number": "1.1.1.1"}, client)

    data = result["data"]
    assert data["recommended_names"] == [
        {"recommended_name": "alcohol dehydrogenase", "go_number": "GO:0004022"}
    ]
    assert data["reactions"][0]["reaction"].startswith("a primary alcohol + NAD+")
    assert data["reactions"][0]["literature"] == ["285045"]
    # An enzyme BRENDA has no systematic name for no longer reads as having no
    # information at all.
    assert data["info"] == []
    client.service.getRecommendedName.assert_called_once()
    client.service.getReaction.assert_called_once()


def test_a_failed_name_lookup_is_named_rather_than_left_as_an_empty_list():
    client = _client(getSystematicName=[], getReaction=[])
    client.service.getRecommendedName = MagicMock(side_effect=RuntimeError("timeout"))
    result = _run("get_enzyme_info", {"ec_number": "1.1.1.1"}, client)

    failures = result["metadata"]["partial_failures"]
    assert any("recommended name" in f and "timeout" in f for f in failures)
