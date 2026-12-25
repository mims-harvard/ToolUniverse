"""cBioPortal answers whose numbers or emptiness misled the caller."""

import json
from pathlib import Path

from tooluniverse.cbioportal_tool import CBioPortalRESTTool

CONFIGS = {
    t["name"]: t
    for t in json.loads(
        (
            Path(__file__).parents[2] / "src/tooluniverse/data/cbioportal_tools.json"
        ).read_text()
    )
}


class Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.headers = body, status, {}

    def json(self):
        return self.body

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code


class Portal:
    """The parts of the cBioPortal API these tools use."""

    genes = {"KRAS": 1, "TTN": 2}
    panels = {"SMALL": [1], "OTHER": [99]}
    # three samples on the panel with KRAS (two of one patient), one on another
    # panel, one never sequenced
    coverage = [
        ("s1", "p1", "SMALL", True),
        ("s2", "p1", "SMALL", True),
        ("s3", "p2", "SMALL", True),
        ("s4", "p3", "OTHER", True),
        ("s5", "p4", None, False),
    ]
    mutations = [("s1", "p1"), ("s1", "p1"), ("s2", "p1")]
    cna = {"s1": -1, "s2": 0, "s3": 2, "s4": -2, "s5": 1}

    def __init__(self):
        self.urls = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        if url.endswith("/molecular-profiles"):
            kinds = {"mut": "MUTATION_EXTENDED", "cna": "COPY_NUMBER_ALTERATION"}
            return Reply(
                [
                    {
                        "molecularProfileId": k,
                        "molecularAlterationType": v,
                        "datatype": "DISCRETE",
                    }
                    for k, v in kinds.items()
                ]
            )
        if "/genes/" in url:
            symbol = url.rsplit("/", 1)[1]
            return Reply({"entrezGeneId": self.genes[symbol], "hugoGeneSymbol": symbol})
        if "/sample-lists/" in url:
            return Reply({}, 200 if url.endswith("st_all") else 404)
        if "/clinical-attributes/" in url:
            name = url.rsplit("/", 1)[1]
            if name not in ("OS_STATUS", "CANCER_TYPE"):
                return Reply({}, 404)
            return Reply({"patientAttribute": name == "OS_STATUS"})
        if "/clinical-data" in url:
            right = ("OS_STATUS" in url) == ("clinicalDataType=PATIENT" in url)
            return Reply([{"value": "x"}] if right else [])
        raise AssertionError(url)

    def post(self, url, json=None, timeout=None):
        self.urls.append(url)
        known = isinstance(json, list) or json["sampleListId"] == "st_all"
        if "gene-panel-data" in url:
            return Reply(
                [
                    {
                        "sampleId": s,
                        "patientId": p,
                        "profiled": ok,
                        **({"genePanelId": panel} if panel else {}),
                    }
                    for s, p, panel, ok in self.coverage
                    if known
                ]
            )
        if "gene-panels/fetch" in url:
            return Reply(
                [
                    {
                        "genePanelId": k,
                        "genes": [{"entrezGeneId": g} for g in self.panels[k]],
                    }
                    for k in json
                ]
            )
        if "/mutations/fetch" in url:
            return Reply(
                [
                    {"sampleId": s, "patientId": p, "entrezGeneId": 1}
                    for s, p in self.mutations
                    if known and 1 in json["entrezGeneIds"]
                ]
            )
        if "discrete-copy-number" in url:
            # the service's default without an event type
            wanted = {-2, 2}
            if "EventType=ALL" in url:
                wanted = {-2, -1, 0, 1, 2}
            return Reply(
                [
                    {
                        "sampleId": s,
                        "patientId": s,
                        "entrezGeneId": 1,
                        "alteration": a,
                    }
                    for s, a in self.cna.items()
                    if known and a in wanted
                ]
            )
        raise AssertionError(url)


def call(name, **arguments):
    tool = CBioPortalRESTTool(CONFIGS[name])
    tool.session = Portal()
    return tool.run({"study_id": "st", **arguments})


def test_mutation_frequency_counts_samples_over_sequenced_samples():
    out = call("cBioPortal_get_mutations", gene_list="KRAS")
    assert out["count"] == 3 and len(out["data"]) == 3
    entry = out["gene_summary"][0]
    # 3 mutations in 2 of the 3 samples whose panel has KRAS, all of one patient
    assert (entry["mutated_samples"], entry["profiled_samples"]) == (2, 3)
    assert (entry["mutated_patients"], entry["profiled_patients"]) == (1, 2)
    assert entry["sample_frequency"] == 0.6667
    assert entry["patient_frequency"] == 0.5


def test_gene_off_the_panel_is_not_reported_as_never_mutated():
    out = call("cBioPortal_get_mutations", gene_list="TTN")
    assert out["count"] == 0
    assert out["gene_summary"][0]["sample_frequency"] is None
    assert "TTN" in out["not_assayed_note"]


def test_summary_only_leaves_the_records_out_and_keeps_the_count():
    out = call("cBioPortal_get_mutations", gene_list="KRAS", summary_only=True)
    assert out["data"] == [] and out["count"] == 3
    assert out["gene_summary"][0]["mutated_samples"] == 2


def test_unknown_sample_list_is_an_error():
    for name in ("cBioPortal_get_mutations", "cBioPortal_get_copy_number_alterations"):
        out = call(name, gene_list="KRAS", sample_list_id="nonsense")
        assert out["status"] == "error" and "nonsense" in out["error"]


def test_copy_number_all_includes_shallow_losses_and_gains():
    out = call("cBioPortal_get_copy_number_alterations", gene_list="KRAS")
    assert out["alteration_counts"] == {
        "shallow_loss": 1,
        "neutral": 1,
        "amplification": 1,
        "deep_deletion": 1,
        "gain": 1,
    }
    assert sorted(r["alteration"] for r in out["data"]) == [-2, -1, 1, 2]


def test_patient_level_attribute_is_asked_for_at_patient_level():
    for spelling in ("OS_STATUS", "os_status"):
        out = call("cBioPortal_get_clinical_data", clinical_attribute_id=spelling)
        assert out["count"] == 1 and out["clinical_data_type"] == "PATIENT"
    out = call("cBioPortal_get_clinical_data", clinical_attribute_id="CANCER_TYPE")
    assert out["count"] == 1 and out["clinical_data_type"] == "SAMPLE"


def test_unknown_clinical_attribute_is_an_error():
    out = call("cBioPortal_get_clinical_data", clinical_attribute_id="NOPE")
    assert out["status"] == "error" and "NOPE" in out["error"]
