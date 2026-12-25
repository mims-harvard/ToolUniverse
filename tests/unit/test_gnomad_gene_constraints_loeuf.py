"""gnomad_get_gene_constraints asks for LOEUF and the Z-scores.

The research guides read pLI, LOEUF and mis_z from this tool, but the query
asked gnomAD for the point estimates only.
"""

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"


@pytest.fixture(scope="module")
def config():
    tools = json.loads((DATA / "gnomad_tools.json").read_text())
    return next(t for t in tools if t["name"] == "gnomad_get_gene_constraints")


def _requested(config):
    query = config["fields"]["query_schema"]
    return set(re.search(r"\bgnomad_constraint \{([^}]*)\}", query).group(1).split())


@pytest.mark.parametrize(
    "field",
    [
        "oe_lof_upper",
        "oe_lof_lower",
        "oe_mis_upper",
        "lof_z",
        "mis_z",
        "syn_z",
        "flags",
    ],
)
def test_query_asks_for_the_field(config, field):
    assert field in _requested(config)


def test_every_requested_field_is_declared(config):
    gene = config["return_schema"]["oneOf"][0]["properties"]["gene"]["properties"]
    assert _requested(config) == set(gene["gnomad_constraint"]["properties"])


def test_description_names_loeuf_as_part_of_the_answer(config):
    assert "oe_lof_upper is LOEUF" in config["description"]
    assert "does NOT include LOEUF" not in config["description"]
