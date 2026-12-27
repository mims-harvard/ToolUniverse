"""gnomAD answered "Variant not found" for every mitochondrial variant.

gnomAD serves mtDNA from a second GraphQL query, `mitochondrial_variant`, not
from `variant`, because an mtDNA call has no exome/genome split and no diploid
genotype. The family only ever sent `variant`, so the two most requested
mitochondrial variants in clinical genetics came back as absent from gnomAD:

    gnomad_get_variant(variant_id="M-3243-A-G")   -> "Variant not found"
    gnomad_get_variant(variant_id="M-8993-T-G")   -> "Variant not found"

gnomAD holds both. Live, dataset gnomad_r4: M-3243-A-G (MELAS m.3243A>G,
rs199474657) has an=56,383 with ac_het=6, ac_hom=0, max_heteroplasmy 0.464,
excluded_ac 51, MitoTIP "possibly_pathogenic" and PON-mt-tRNA
"likely_pathogenic". A carrier-frequency or penetrance question answered from
"not in gnomAD" is answered wrongly.

The same tools also never requested v4's `joint` callset -- the exomes and
genomes called together, which is the frequency gnomAD's own v4 variant page
reports, with a jointly computed faf95 (the ACMG BA1/BS1 filtering allele
frequency) and its own `filters`. Those filters are not derivable from the two
blocks: on GJB2 c.35delG (13-20189546-AC-A) and APOE rs7412 (19-44908822-C-T)
exome and genome both pass QC while `joint.filters` is
["discrepant_frequencies"] -- gnomAD saying the two disagree.

Fully offline: `requests.Session.post` is patched.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gnomad_tool import (
    gnomADGetVariantPopulations,
    gnomADGraphQLQueryTool,
    mitochondrial_variant_id,
)

pytestmark = pytest.mark.unit


# The live gnomad_r4 answer for M-3243-A-G, trimmed to the fields the tools ask
# for; the population rows are two of the real ones.
_MITO_PAYLOAD = {
    "variant_id": "M-3243-A-G",
    "reference_genome": "GRCh38",
    "pos": 3243,
    "ref": "A",
    "alt": "G",
    "rsid": "rs199474657",
    "rsids": ["rs199474657"],
    "an": 56383,
    "ac_hom": 0,
    "ac_het": 6,
    "ac_hom_mnv": 0,
    "excluded_ac": 51,
    "max_heteroplasmy": 0.464,
    "filters": [],
    "flags": [],
    "haplogroup_defining": False,
    "mitotip_score": 13.3483,
    "mitotip_trna_prediction": "possibly_pathogenic",
    "pon_mt_trna_prediction": "likely_pathogenic",
    "pon_ml_probability_of_pathogenicity": 0.732748,
    "populations": [
        {"id": "afr", "an": 14332, "ac_hom": 0, "ac_het": 3},
        {"id": "nfe", "an": 25831, "ac_hom": 0, "ac_het": 2},
    ],
}

# GJB2 c.35delG in gnomad_r4, with the joint callset the tools now request.
_JOINT_PAYLOAD = {
    "variant_id": "13-20189546-AC-A",
    "chrom": "13",
    "pos": 20189546,
    "ref": "AC",
    "alt": "A",
    "rsid": "rs80338939",
    "genome": {"ac": 952, "an": 151882, "af": 0.006268023860628646},
    "exome": {"ac": 10423, "an": 1461600, "af": 0.007131226053639847},
    "joint": {
        "ac": 11375,
        "an": 1613482,
        "homozygote_count": 38,
        "hemizygote_count": 0,
        "filters": ["discrepant_frequencies"],
        "populations": [{"id": "nfe", "ac": 7000, "an": 800000}],
    },
}

_GET_VARIANT_CONFIG = {
    "name": "gnomad_get_variant",
    "fields": {
        "query_schema": (
            "query($variantId: String!, $dataset: DatasetId!) { variant { joint } }"
        ),
        "variable_map": {"variant_id": "variantId"},
        "default_variables": {"dataset": "gnomad_r4"},
        "mitochondrial_variants": True,
    },
}

_POPULATIONS_CONFIG = {"name": "gnomad_get_variant_populations", "fields": {}}


class _Recorder:
    """Answers whatever query it is sent and remembers the GraphQL it saw."""

    def __init__(self, payload, key):
        self.payload = payload
        self.key = key
        self.queries = []
        self.variables = []

    def __call__(self, url, json=None, **kwargs):
        body = json or {}
        self.queries.append(body.get("query", ""))
        self.variables.append(body.get("variables", {}))
        response = MagicMock()
        response.json.return_value = {"data": {self.key: self.payload}}
        response.raise_for_status.return_value = None
        response.status_code = 200
        response.url = "https://gnomad.broadinstitute.org/api"
        return response


def _run(tool_cls, config, arguments, recorder):
    tool = tool_cls(config)
    with patch.object(tool.session, "post", side_effect=recorder):
        return tool.run(arguments)


class TestMitochondrialVariantsAreFound:
    """The mtDNA callset answers instead of 'Variant not found'."""

    def test_get_variant_answers_a_mitochondrial_variant(self):
        recorder = _Recorder(_MITO_PAYLOAD, "mitochondrial_variant")
        result = _run(
            gnomADGraphQLQueryTool,
            _GET_VARIANT_CONFIG,
            {"variant_id": "M-3243-A-G"},
            recorder,
        )
        assert result["status"] == "success"
        assert "mitochondrial_variant(" in recorder.queries[0]
        variant = result["data"]["variant"]
        assert variant["an"] == 56383
        assert variant["ac_het"] == 6
        assert variant["max_heteroplasmy"] == 0.464
        assert variant["mitotip_trna_prediction"] == "possibly_pathogenic"
        # mtDNA has no exome/genome split; saying so is part of the answer.
        assert variant["genome"] is None and variant["exome"] is None
        assert variant["callset"] == "mitochondrial"
        assert "heteroplasmic" in result["data"]["dataset_note"]
        assert result["data"]["dataset"] == "gnomad_r4"

    def test_populations_tool_answers_a_mitochondrial_variant(self):
        recorder = _Recorder(_MITO_PAYLOAD, "mitochondrial_variant")
        result = _run(
            gnomADGetVariantPopulations,
            _POPULATIONS_CONFIG,
            {"variant_id": "M-3243-A-G"},
            recorder,
        )
        assert result["status"] == "success"
        populations = result["data"]["populations"]
        assert [p["id"] for p in populations] == ["afr", "nfe"]
        # af_het is computed here: gnomAD gives counts only for mtDNA.
        assert populations[0]["ac_het"] == 3
        assert populations[0]["af_het"] == pytest.approx(3 / 14332)
        assert populations[0]["af_hom"] == 0.0

    @pytest.mark.parametrize(
        "written,expected",
        [
            ("M-3243-A-G", "M-3243-A-G"),
            ("MT-3243-A-G", "M-3243-A-G"),
            ("chrM-3243-A-G", "M-3243-A-G"),
            ("chrM:8993:T:G", "M-8993-T-G"),
            ("mt-8993-T-G", "M-8993-T-G"),
        ],
    )
    def test_the_spellings_people_type_all_reach_gnomad(self, written, expected):
        """gnomAD resolves only `M-`; MT-/chrM- were 'Variant not found'."""
        assert mitochondrial_variant_id(written) == expected

    @pytest.mark.parametrize(
        "written", ["13-20189546-AC-A", "rs80338939", "X-154532000-C-T", "", None]
    )
    def test_nuclear_variants_are_not_diverted(self, written):
        assert mitochondrial_variant_id(written) is None

    def test_a_dataset_without_mtdna_is_said_to_have_none(self):
        """v2, ExAC and every v3/v4 subset carry no mtDNA callset."""
        recorder = _Recorder(_MITO_PAYLOAD, "mitochondrial_variant")
        result = _run(
            gnomADGraphQLQueryTool,
            _GET_VARIANT_CONFIG,
            {"variant_id": "M-3243-A-G", "dataset": "gnomad_r4_non_ukb"},
            recorder,
        )
        assert result["status"] == "error"
        assert "no mitochondrial callset" in result["error"]
        assert "gnomad_r4" in result["error"]
        assert recorder.queries == []

    def test_an_absent_mitochondrial_variant_names_what_was_asked(self):
        recorder = _Recorder(None, "mitochondrial_variant")
        result = _run(
            gnomADGraphQLQueryTool,
            _GET_VARIANT_CONFIG,
            {"variant_id": "M-99999-A-G"},
            recorder,
        )
        assert result["status"] == "error"
        assert "M-99999-A-G" in result["error"]
        assert result["data"] is None


class TestJointCallset:
    """v4's combined exome+genome frequencies reach the caller."""

    def test_get_variant_requests_and_returns_joint(self):
        recorder = _Recorder(_JOINT_PAYLOAD, "variant")
        result = _run(
            gnomADGraphQLQueryTool,
            _GET_VARIANT_CONFIG,
            {"variant_id": "13-20189546-AC-A"},
            recorder,
        )
        joint = result["data"]["variant"]["joint"]
        assert joint["ac"] == 11375
        assert joint["an"] == 1613482
        # the flag only the joint callset carries: both blocks passed QC
        assert joint["filters"] == ["discrepant_frequencies"]

    def test_populations_tool_asks_for_joint_and_computes_its_af(self):
        recorder = _Recorder(_JOINT_PAYLOAD, "variant")
        result = _run(
            gnomADGetVariantPopulations,
            _POPULATIONS_CONFIG,
            {"variant_id": "13-20189546-AC-A"},
            recorder,
        )
        assert "joint {" in recorder.queries[0]
        joint = result["data"]["joint"]
        assert joint["ac"] == 11375
        assert joint["af"] == pytest.approx(11375 / 1613482)
        assert joint["populations"][0]["af"] == pytest.approx(7000 / 800000)

    def test_joint_is_null_for_callsets_that_had_no_joint_call(self):
        payload = {**_JOINT_PAYLOAD, "joint": None, "exome": None}
        recorder = _Recorder(payload, "variant")
        result = _run(
            gnomADGetVariantPopulations,
            _POPULATIONS_CONFIG,
            {"variant_id": "13-20189546-AC-A", "dataset": "gnomad_r3"},
            recorder,
        )
        assert result["data"]["joint"] is None
        assert result["status"] == "success"


class TestAFailedRequestIsNotAnAbsence:
    """Only gnomAD's own "Variant not found" may read as absence."""

    def _error_response(self, body=None, exception=None):
        tool = gnomADGraphQLQueryTool(_GET_VARIANT_CONFIG)

        def post(url, json=None, **kwargs):
            if exception is not None:
                raise exception
            response = MagicMock()
            response.json.return_value = body
            response.raise_for_status.return_value = None
            response.status_code = 200
            response.url = "https://gnomad.broadinstitute.org/api"
            return response

        with patch.object(tool.session, "post", side_effect=post):
            return tool.run({"variant_id": "M-3243-A-G"})

    def test_gnomads_variant_not_found_is_absence(self):
        """This one does come back as "no such mitochondrial variant"."""
        result = self._error_response(
            {
                "data": {"mitochondrial_variant": None},
                "errors": [{"message": "Variant not found"}],
            }
        )
        assert result["status"] == "error"
        assert "No mitochondrial variant 'M-3243-A-G'" in result["error"]

    def test_a_server_error_stays_a_server_error(self):
        import requests

        result = self._error_response(
            exception=requests.exceptions.HTTPError("500 Server Error")
        )
        assert result["status"] == "error"
        assert "No mitochondrial variant" not in result["error"]

    def test_a_timeout_stays_a_timeout(self):
        import requests

        result = self._error_response(
            exception=requests.exceptions.Timeout("timed out")
        )
        assert result["status"] == "error"
        assert "No mitochondrial variant" not in result["error"]

    def test_any_other_graphql_error_is_returned_as_it_is(self):
        result = self._error_response(
            {"data": None, "errors": [{"message": "Internal server error"}]}
        )
        assert result["status"] == "error"
        assert "Internal server error" in result["error"]
        assert "No mitochondrial variant" not in result["error"]


class TestTheSpellingsOfOneMitochondrialVariant:
    """gnomAD resolves only M-pos-REF-ALT with upper-case alleles."""

    @pytest.mark.parametrize(
        "written",
        [
            "M-3243-A-G",
            "m-3243-a-g",
            "MT-3243-A-G",
            "chrM-3243-a-g",
            "chrMT:3243:A:G",
            "  M-3243-A-G  ",
            # HGVS, how an mtDNA variant is normally written
            "m.3243A>G",
            "M.3243a>g",
            "chrM:m.3243A>G",
            "NC_012920.1:m.3243A>G",
            "chrM:g.3243A>G",
            "MT:g.3243A>G",
        ],
    )
    def test_every_spelling_reaches_the_same_gnomad_id(self, written):
        assert mitochondrial_variant_id(written) == "M-3243-A-G"

    @pytest.mark.parametrize(
        "written",
        [
            # a nuclear HGVS id must not be diverted to the mtDNA query
            "g.3243A>G",
            "chr13:g.20189546A>G",
            "NC_000013.11:g.20189546A>G",
            # not a substitution: gnomAD has no id of this shape
            "m.3243delA",
            "chrM:m.8993_8994insT",
            "13-20189546-AC-A",
        ],
    )
    def test_what_must_not_be_treated_as_mitochondrial(self, written):
        assert mitochondrial_variant_id(written) is None


class TestTheDefaultDatasetHoldsTheExomes:
    """gnomad_r3 is genomes-only; an exome-only variant read as "not found"."""

    def test_the_shipped_default_is_the_joint_v4_callset(self):
        import json
        from pathlib import Path

        configs = json.loads(
            (
                Path(__file__).parents[2] / "src/tooluniverse/data/gnomad_tools.json"
            ).read_text()
        )
        for config in configs:
            defaults = (config.get("fields") or {}).get("default_variables") or {}
            if "dataset" in defaults:
                assert defaults["dataset"] == "gnomad_r4", config["name"]
            declared = (
                (config.get("parameter") or {}).get("properties", {}).get("dataset")
            )
            if declared and "default" in declared:
                assert declared["default"] == "gnomad_r4", config["name"]

    def test_an_absent_variant_names_the_callset_and_the_build(self):
        """BRAF V600E is in gnomad_r4 and not in r3; "Variant not found" hid which."""
        recorder = _Recorder(None, "variant")

        def post(url, json=None, **kwargs):
            response = MagicMock()
            response.json.return_value = {
                "data": {"variant": None},
                "errors": [{"message": "Variant not found"}],
            }
            response.raise_for_status.return_value = None
            response.status_code = 200
            response.url = "https://gnomad.broadinstitute.org/api"
            return response

        tool = gnomADGraphQLQueryTool(_GET_VARIANT_CONFIG)
        with patch.object(tool.session, "post", side_effect=post):
            result = tool.run({"variant_id": "7-140753336-A-T", "dataset": "gnomad_r3"})
        assert result["status"] == "error"
        assert "7-140753336-A-T" in result["error"]
        assert "gnomad_r3" in result["error"]
        assert "GRCh38" in result["error"]
        assert result["dataset"] == "gnomad_r3"
        assert recorder.queries == []


def test_with_hgvs_and_rsid_input_the_mitochondrial_query_still_answers():
    """chrM:g.3243A>G must not be rewritten for the nuclear query."""
    recorder = _Recorder(_MITO_PAYLOAD, "mitochondrial_variant")
    result = _run(
        gnomADGraphQLQueryTool,
        _GET_VARIANT_CONFIG,
        {"variant_id": "chrM:g.3243A>G"},
        recorder,
    )
    assert result["status"] == "success"
    assert "mitochondrial_variant(" in recorder.queries[0]


def test_an_unknown_rsid_may_be_a_mitochondrial_variant():
    """gnomAD holds rs199474657 (m.3243A>G) but finds it by position only."""
    response = MagicMock(status_code=200)
    response.json.return_value = {"errors": [{"message": "Variant not found"}]}
    tool = gnomADGraphQLQueryTool(_GET_VARIANT_CONFIG)
    with patch.object(tool.session, "post", return_value=response):
        result = tool.run({"variant_id": "rs199474657"})
    assert result["status"] == "error"
    assert "M-3243-A-G" in result["error"]
