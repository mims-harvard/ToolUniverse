"""Guard against silent field drops in the PGS Catalog wrappers.

Each PGS Catalog endpoint under audit returns more per record than the wrapper
used to surface. The bodies below are trimmed captures of real
pgscatalog.org/rest responses (PGS000018 metaGRS_CAD; PPM000590 / PPM000016),
so the assertions below are "the wrapper must not drop a field the API sent",
measured on real values -- not on a synthetic shape.

RED on origin/main:
  * get_scores_by_trait returned only _score_summary (9 keys), dropping the
    ancestry distribution, discovery-GWAS samples, harmonized scoring files,
    licence and method params that score/search?trait_id= returns on every row
    (identical shape to score/{id}).
  * get_score dropped variants_interactions.
  * get_performance_metrics dropped each evaluation sample's provenance
    (source_PMID / source_GWAS_catalog / source_DOI), follow-up time, age and
    percent-male.
GREEN after the fix, which reads those fields through.
"""

from tooluniverse.pgs_catalog_tool import PGSCatalogTool

# --- trimmed real response bodies -------------------------------------------

_SCORE = {
    "id": "PGS000018",
    "name": "metaGRS_CAD",
    "trait_reported": "Coronary artery disease",
    "variants_number": 1745179,
    "variants_interactions": 0,
    "method_name": "metaGRS",
    "method_params": "metaGRS log(HR) mixing weights: GRS46K=0.1278, ...",
    "variants_genomebuild": "hg19",
    "weight_type": "NR",
    "publication": {
        "firstauthor": "Inouye M",
        "journal": "J Am Coll Cardiol",
        "date_publication": "2018-10-08",
        "PMID": 30309464,
        "doi": "10.1016/j.jacc.2018.07.079",
    },
    "ftp_scoring_file": "https://ftp.ebi.ac.uk/pub/.../PGS000018.txt.gz",
    "ftp_harmonized_scoring_files": {
        "GRCh37": {
            "positions": "https://ftp.ebi.ac.uk/pub/.../PGS000018_hmPOS_GRCh37.txt.gz"
        },
        "GRCh38": {
            "positions": "https://ftp.ebi.ac.uk/pub/.../PGS000018_hmPOS_GRCh38.txt.gz"
        },
    },
    "license": "PGS obtained from the Catalog should be cited appropriately.",
    "matches_publication": True,
    "date_release": "2019-10-14",
    "trait_additional": None,
    "trait_efo": [{"id": "MONDO_0005010", "label": "coronary artery disorder"}],
    "ancestry_distribution": {
        "gwas": {"dist": {"EUR": 100}, "count": 86995},
        "eval": {"dist": {"EUR": 100}, "count": 6},
    },
    "samples_training": [],
    "samples_variants": [
        {
            "sample_number": 11323,
            "ancestry_broad": "East Asian",
            "ancestry_free": "",
            "source_PMID": 29212778,
            "source_GWAS_catalog": "GCST005194",
            "cohorts": [{"name_short": "BBJ"}],
        },
    ],
}

_PERF_FOLLOWUP = {
    "id": "PPM000590",
    "associated_pgs_id": "PGS000013",
    "phenotyping_reported": "Incident CHD",
    "covariates": "age, sex",
    "performance_comments": None,
    "performance_metrics": {"effect_sizes": [], "class_acc": [], "othermetrics": []},
    "publication": {"firstauthor": "Abraham G", "journal": "Eur Heart J"},
    "sampleset": {
        "id": "PSS000290",
        "samples": [
            {
                "sample_number": 3406,
                "sample_cases": None,
                "sample_controls": None,
                "sample_percent_male": 46.0,
                "sample_age": {
                    "estimate_type": "mean",
                    "estimate": 49.0,
                    "unit": "years",
                },
                "ancestry_broad": "European",
                "ancestry_free": "",
                "ancestry_country": "",
                "ancestry_additional": None,
                "phenotyping_free": "",
                "followup_time": {
                    "estimate_type": "median",
                    "estimate": 11.7,
                    "unit": "years",
                },
                "cohorts": [{"name_short": "FINRISK"}],
                "cohorts_additional": None,
                "source_PMID": None,
                "source_DOI": None,
                "source_GWAS_catalog": None,
            },
        ],
    },
}

_PERF_PMID = {
    "id": "PPM000016",
    "associated_pgs_id": "PGS000011",
    "phenotyping_reported": None,
    "covariates": None,
    "performance_comments": None,
    "performance_metrics": {"effect_sizes": [], "class_acc": [], "othermetrics": []},
    "publication": {"firstauthor": "Mavaddat N"},
    "sampleset": {
        "id": "PSS000016",
        "samples": [
            {
                "sample_number": 100,
                "sample_cases": 50,
                "sample_controls": 50,
                "sample_percent_male": None,
                "sample_age": None,
                "ancestry_broad": "European",
                "ancestry_free": "",
                "ancestry_country": "",
                "ancestry_additional": None,
                "phenotyping_free": "",
                "followup_time": None,
                "cohorts": [],
                "cohorts_additional": None,
                "source_PMID": 8429286,
                "source_DOI": None,
                "source_GWAS_catalog": None,
            },
        ],
    },
}


def _tool(operation, body):
    t = PGSCatalogTool({"name": "x", "fields": {"operation": operation}})
    t._request = lambda path, params=None: (body, None)
    return t


def test_get_scores_by_trait_surfaces_full_record():
    """score/search returns the full record; the list must not re-trim it."""
    t = _tool("get_scores_by_trait", {"count": 1, "results": [_SCORE]})
    row = t.run({"operation": "get_scores_by_trait", "trait_id": "MONDO_0005010"})[
        "data"
    ][0]
    # the transferability + application fields a caller compares to pick a score
    assert row["ancestry_distribution"] == _SCORE["ancestry_distribution"]
    assert row["harmonized_scoring_files"] == _SCORE["ftp_harmonized_scoring_files"]
    assert row["license"] == _SCORE["license"]
    assert row["method_params"] == _SCORE["method_params"]
    assert row["trait_efo"] == [
        {"id": "MONDO_0005010", "label": "coronary artery disorder"}
    ]
    assert row["variants_interactions"] == 0
    # samples_variants carries the discovery-GWAS ancestry/size/accession
    assert row["samples_variants"][0]["source_GWAS_catalog"] == "GCST005194"


def test_get_score_surfaces_variants_interactions():
    t = _tool("get_score", _SCORE)
    data = t.run({"operation": "get_score", "pgs_id": "PGS000018"})["data"]
    assert "variants_interactions" in data
    assert data["variants_interactions"] == 0


def test_get_performance_metrics_surfaces_eval_sample_provenance():
    t = _tool("get_performance_metrics", {"count": 1, "results": [_PERF_FOLLOWUP]})
    s = t.run({"operation": "get_performance_metrics", "pgs_id": "PGS000013"})["data"][
        0
    ]["evaluation_samples"][0]
    assert s["followup_time"] == {
        "estimate_type": "median",
        "estimate": 11.7,
        "unit": "years",
    }
    assert s["sample_age"]["estimate"] == 49.0
    assert s["sample_percent_male"] == 46.0

    t2 = _tool("get_performance_metrics", {"count": 1, "results": [_PERF_PMID]})
    s2 = t2.run({"operation": "get_performance_metrics", "pgs_id": "PGS000011"})[
        "data"
    ][0]["evaluation_samples"][0]
    assert s2["source_PMID"] == 8429286
