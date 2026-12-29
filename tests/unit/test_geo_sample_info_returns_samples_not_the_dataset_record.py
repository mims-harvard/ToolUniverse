"""geo_get_sample_info answered with the dataset record and no sample at all.

``GEOGetSampleInfo`` was a byte-for-byte copy of ``GEOGetDatasetInfo``: both
ran ``esummary`` on the accession and returned the series/DataSet summary. A
caller asking for "sample information ... including sample characteristics and
experimental conditions" -- the tool's own description -- got one dataset
record, zero samples, and ``status: success``. Measured live on 2026-12-29,
``geo_get_sample_info(dataset_id='GDS1234')`` and
``geo_get_dataset_info(dataset_id='GDS1234')`` returned identical 1976-byte
payloads.

The per-sample fields it promises (source name, organism, molecule, the
``characteristics_chN`` that carry the experimental conditions, protocols,
platform) exist only in GEO's SOFT sample records, which the tool now reads.

No network: the accession display and E-utilities responses are faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.geo_tool import GEOGetSampleInfo

pytestmark = pytest.mark.unit


SOFT_TWO_SAMPLES = """^SAMPLE = GSM49958
!Sample_title = PFR3K650E_replicate_1
!Sample_geo_accession = GSM49958
!Sample_source_name_ch1 = PC12 line PFR3K650E
!Sample_organism_ch1 = Rattus norvegicus
!Sample_taxid_ch1 = 10116
!Sample_characteristics_ch1 = genotype: FGFR3 K650E
!Sample_characteristics_ch1 = induction: 24 hr
!Sample_molecule_ch1 = total RNA
!Sample_extract_protocol_ch1 = Trizol, 25 \xb5g total RNA
!Sample_platform_id = GPL85
!Sample_contact_email = someone@example.org
!Sample_contact_name = A,B,Submitter
!Sample_series_id = GSE2606
!Sample_data_row_count = 8799
^SAMPLE = GSM49962
!Sample_title = PFR3_replicate_1
!Sample_geo_accession = GSM49962
!Sample_source_name_ch1 = PC12 line PFR3
!Sample_organism_ch1 = Rattus norvegicus
!Sample_characteristics_ch1 = genotype: wild type FGFR3
!Sample_platform_id = GPL85
!Sample_series_id = GSE2606
"""


def _tool():
    return GEOGetSampleInfo(
        {
            "name": "geo_get_sample_info",
            "fields": {"endpoint": "/esummary.fcgi", "return_format": "JSON"},
            "parameter": {"properties": {}, "required": ["dataset_id"]},
        }
    )


@pytest.fixture
def soft(monkeypatch):
    """Serve the SOFT sample records; record what was asked for."""
    asked = {}

    def fake_get(url, params=None, timeout=None, **kwargs):
        asked["url"] = url
        asked["params"] = dict(params or {})
        return SimpleNamespace(
            status_code=200,
            content=SOFT_TWO_SAMPLES.encode("utf-8"),
            text=SOFT_TWO_SAMPLES,
            url=url,
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr("tooluniverse.geo_tool.requests.get", fake_get)
    return asked


def test_a_series_returns_its_samples_with_their_characteristics(soft):
    result = _tool().run({"dataset_id": "GSE2606"})

    assert result["status"] == "success"
    samples = result["data"]["samples"]
    # On origin/main this list does not exist at all: the payload was
    # {"status", "data": {"header", "result"}} straight from esummary.
    assert [s["accession"] for s in samples] == ["GSM49958", "GSM49962"]

    first = samples[0]
    assert first["source_name_ch1"] == "PC12 line PFR3K650E"
    assert first["organism_ch1"] == "Rattus norvegicus"
    assert first["platform_id"] == "GPL85"
    # A SOFT key that repeats keeps every value; dropping the second one would
    # lose half of the experimental conditions.
    assert first["characteristics_ch1"] == [
        "genotype: FGFR3 K650E",
        "induction: 24 hr",
    ]
    # The records are UTF-8 and acc.cgi declares no charset.
    assert "25 \xb5g" in first["extract_protocol_ch1"]

    assert soft["url"].endswith("/geo/query/acc.cgi")
    assert soft["params"]["acc"] == "GSE2606"
    assert soft["params"]["targ"] == "gsm"

    meta = result["metadata"]
    assert meta["record_type"] == "GSE"
    assert meta["total_samples"] == 2
    assert meta["returned"] == 2
    assert meta["has_more"] is False


def test_submitter_contact_fields_are_left_out_and_said_to_be(soft):
    result = _tool().run({"dataset_id": "GSE2606"})
    first = result["data"]["samples"][0]

    assert not [key for key in first if key.startswith("contact_")]
    assert "contact" in result["metadata"]["omitted_fields"].lower()


def test_paging_discloses_the_samples_it_left_out(soft):
    result = _tool().run({"dataset_id": "GSE2606", "limit": 1})

    assert [s["accession"] for s in result["data"]["samples"]] == ["GSM49958"]
    meta = result["metadata"]
    assert meta["total_samples"] == 2
    assert meta["returned"] == 1
    assert meta["has_more"] is True
    assert meta["truncated"] is True
    assert meta["next_offset"] == 1


def test_a_curated_dataset_returns_only_the_samples_it_selects(monkeypatch, soft):
    """A GDS is a subset of its series, so the series' sample list is not its."""

    def fake_accession_to_uid(self, accession, db):
        return {"status": "success", "uid": "1234"}

    def fake_make_request(self, endpoint, params):
        return {
            "status": "success",
            "data": {
                "result": {
                    "1234": {
                        "accession": "GDS1234",
                        "entrytype": "GDS",
                        "gse": "2606",
                        "subsetinfo": "2 genotype/variation",
                        # The DataSet selects one of the series' two samples.
                        "samples": [{"accession": "GSM49958", "title": "mutant"}],
                    }
                }
            },
        }

    monkeypatch.setattr(
        "tooluniverse.geo_tool.GEORESTTool._accession_to_uid", fake_accession_to_uid
    )
    monkeypatch.setattr(
        "tooluniverse.ncbi_eutils_tool.NCBIEUtilsTool._make_request", fake_make_request
    )

    result = _tool().run({"dataset_id": "GDS1234"})

    assert result["status"] == "success"
    assert [s["accession"] for s in result["data"]["samples"]] == ["GSM49958"]
    meta = result["metadata"]
    assert meta["record_type"] == "GDS"
    assert meta["series"] == "GSE2606"
    assert meta["total_samples"] == 1
    assert "curated DataSet" in meta["note"]
    # The series' SOFT record is what was fetched, not the GDS accession.
    assert soft["params"]["acc"] == "GSE2606"


def test_a_web_page_instead_of_the_records_is_not_zero_samples(monkeypatch):
    """An unknown or unreleased accession gets an HTML page, HTTP 200."""

    def fake_get(url, params=None, timeout=None, **kwargs):
        return SimpleNamespace(
            status_code=200,
            content=b"<!DOCTYPE HTML><html><body>Could not find</body></html>",
            text="<!DOCTYPE HTML><html><body>Could not find</body></html>",
            url=url,
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr("tooluniverse.geo_tool.requests.get", fake_get)

    result = _tool().run({"dataset_id": "GSE999999999"})

    assert result["status"] == "error"
    assert "not an answer that the record has no samples" in result["error"]


def test_a_platform_is_refused_rather_than_answered_with_nothing():
    result = _tool().run({"dataset_id": "GPL570"})

    assert result["status"] == "error"
    assert "platform" in result["error"]
    assert "geo_search_datasets" in result["error"]
