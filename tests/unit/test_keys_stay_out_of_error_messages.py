"""A failed request must not put the user's API key into the answer.

``requests`` names the whole address in its error text, and these services take
the key as part of the address.
"""

import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
import requests

from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit

DATA = Path(__file__).parents[2] / "src/tooluniverse/data"
KEY = "TESTKEY0123456789"
CASES = {
    "BioGRID_get_interactions": ("biogrid_tools.json", "BIOGRID_API_KEY"),
    "OMIM_search": ("omim_tools.json", "OMIM_API_KEY"),
    "OMIM_get_gene_map": ("omim_tools.json", "OMIM_API_KEY"),
    "umls_get_concept_details": ("umls_tools.json", "UMLS_API_KEY"),
    "ClinVar_get_submitted_records": ("clinvar_submitted_tools.json", "NCBI_API_KEY"),
    "FAERS_count_death_related_by_drug": ("fda_drug_adverse_event_tools.json", None),
    "FAERS_search_serious_reports_by_drug": (
        "fda_drug_adverse_event_detail_tools.json",
        None,
    ),
    "FAERS_filter_serious_events": ("faers_analytics_tools.json", None),
    "FDA_get_drug_label": ("openfda_label_tools.json", None),
    "FDA_get_boxed_warning_info_by_drug_name": ("fda_drug_labeling_tools.json", None),
    "BioGRIDORCS_get_screen": ("biogridorcs_tools.json", "BIOGRID_ACCESS_KEY"),
    "iCite_search_publications": ("icite_tools.json", "NCBI_API_KEY"),
    "LDlink_get_proxies": ("ldlink_tools.json", "LDLINK_TOKEN"),
    "PubMed_Guidelines_Search": ("unified_guideline_tools.json", "NCBI_API_KEY"),
    "MedGen_search_conditions": ("medgen_tools.json", "NCBI_API_KEY"),
    "ADA_search_standards": ("ada_aha_nccn_tools.json", "NCBI_API_KEY"),
    "ACC_list_guidelines": ("ada_aha_nccn_tools.json", "NCBI_API_KEY"),
    "IDSA_search_guidelines": ("ada_aha_nccn_tools.json", "NCBI_API_KEY"),
    "NCCN_search_guidelines": ("ada_aha_nccn_tools.json", "NCBI_API_KEY"),
}


def refused(self, request, **kwargs):
    where = urlsplit(request.url)
    sent.append(request.url)
    raise requests.ConnectionError(
        f"HTTPSConnectionPool(host='{where.hostname}', port=443): Max retries "
        f"exceeded with url: {where.path}?{where.query} (Caused by X('refused'))"
    )


def unauthorized(self, request, **kwargs):
    sent.append(request.url)
    response = requests.Response()
    response.status_code = 401
    response.reason = "Unauthorized"
    response.url = request.url
    response.request = request
    response._content = b"{}"
    return response


sent = []


@pytest.mark.parametrize("failure", [refused, unauthorized])
@pytest.mark.parametrize("name", CASES)
def test_the_key_is_not_in_the_answer(name, failure, monkeypatch):
    config_file, key_name = CASES[name]
    for variable in (key_name, "BIOGRID_ACCESS_KEY", "FDA_API_KEY"):
        if variable:
            monkeypatch.setenv(variable, KEY)
    configs = json.loads((DATA / config_file).read_text())
    config = next(c for c in configs if c["name"] == name)
    example = config["test_examples"][0]
    sent.clear()
    with (
        patch("requests.adapters.HTTPAdapter.send", failure),
        patch("time.sleep"),
    ):
        answer = get_tool_class_lazy(config["type"])(config).run(dict(example))
    assert any(KEY in url for url in sent), "the key was never sent"
    assert KEY not in json.dumps(answer, default=str)
