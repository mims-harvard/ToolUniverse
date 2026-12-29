"""Three GTEx endpoints answered about a gene id the caller never sent.

GTEx datasets are annotated against a fixed GENCODE release and the API matches
only ids carrying that release's version suffix, so the tool re-resolves the id
it was given: ask gtex_v8 about ``ENSG00000164308.18`` and it queries
``ENSG00000164308.16``. The list-resolving path says so. These three did not --
they substituted and then answered as though the caller's own id had been used,
which reads as "this is what your gene does" rather than "this is what a
neighbouring annotation version of your gene does".

Measured live before the change, on gtex_v8:

- ``GTEx_get_multi_tissue_eqtls`` with ``.18`` -> 250 rows, no mention of .16
- ``GTEx_get_finemapping_and_independent_eqtl`` with ``.18`` -> 149 rows, same
- ``GTEx_calculate_eqtl`` with its own declared example's gene at ``.7``
  instead of ``.5`` -> success, same

and after it, each reports ``gene_id_requested``, ``gene_id_used`` and a
``gene_id_resolution`` sentence naming the release. An id that needed no
substitution reports none of the three, so their presence is itself the signal.
"""

from unittest.mock import patch

from tooluniverse.gtex_v2_tool import GTExV2Tool

_ASKED = "ENSG00000164308.18"
_HELD = "ENSG00000164308.16"


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _fake_get(url, params=None, timeout=None):
    """Answer the resolver with the version gtex_v8 holds, then any query."""
    if "/reference/gene" in url:
        return _FakeResponse({"data": [{"gencodeId": _HELD}]})
    if "/dyneqtl" in url:
        return _FakeResponse({"pValue": 0.01, "nes": 0.5})
    return _FakeResponse({"data": [{"gencodeId": _HELD, "pValue": 0.01}]})


def _call(operation, **extra):
    tool = GTExV2Tool({"name": "GTEx_v2", "type": "GTExV2Tool"})
    arguments = {"operation": operation, "gencode_id": _ASKED, "dataset_id": "gtex_v8"}
    arguments.update(extra)
    with patch("tooluniverse.gtex_v2_tool.requests.get", _fake_get):
        return tool.run(arguments)


def _assert_discloses(answer, where):
    assert answer.get("status") == "success", f"{where}: {answer}"
    assert answer.get("gene_id_requested") == _ASKED, (
        f"{where} answers about {_HELD} without saying the caller asked about "
        f"{_ASKED}: {sorted(answer)}"
    )
    assert answer.get("gene_id_used") == _HELD, f"{where}: {sorted(answer)}"
    note = answer.get("gene_id_resolution") or ""
    assert _ASKED in note and _HELD in note, f"{where} note: {note!r}"
    assert "GENCODE" in note, f"{where} does not name the release: {note!r}"


def test_multi_tissue_eqtls_says_which_gene_id_it_used():
    _assert_discloses(_call("get_multi_tissue_eqtls"), "get_multi_tissue_eqtls")


def test_finemapping_says_which_gene_id_it_used():
    _assert_discloses(
        _call("get_finemapping_and_independent_eqtl"),
        "get_finemapping_and_independent_eqtl",
    )


def test_calculate_eqtl_says_which_gene_id_it_used():
    _assert_discloses(
        _call(
            "calculate_eqtl",
            variant_id="chr1_64764_C_T_b38",
            tissue_site_detail_id="Whole_Blood",
        ),
        "calculate_eqtl",
    )


def test_an_id_that_needed_no_substitution_reports_none():
    """The three fields are present only when something was changed."""
    tool = GTExV2Tool({"name": "GTEx_v2", "type": "GTExV2Tool"})
    with patch("tooluniverse.gtex_v2_tool.requests.get", _fake_get):
        answer = tool.run(
            {
                "operation": "get_multi_tissue_eqtls",
                "gencode_id": _HELD,
                "dataset_id": "gtex_v8",
            }
        )
    assert answer.get("status") == "success"
    for field in ("gene_id_requested", "gene_id_used", "gene_id_resolution"):
        assert field not in answer, (
            f"{field} is present for an id that was not substituted, so its "
            f"presence no longer tells the caller anything: {sorted(answer)}"
        )
