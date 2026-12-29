"""IMGT's germline record_count must count the FASTA, not its preview.

``IMGT_get_germline_gene_fasta`` returns the complete GENElect answer in
``fasta`` and a five-header preview in ``first_records``. ``record_count`` was
rewritten to ``len(headers[:5])``, so it reported 5 for every gene type: the 61
mouse TRBV reference alleles and the 687 human IGHV ones both read as five
(measured live on 2026-12-29, ``record_count: 5`` beside
``total_first_records: 61``).
"""

from typing import Any

import pytest

from tooluniverse.imgt_tool import IMGTTool

pytestmark = pytest.mark.unit

_RECORDS = 7
_FASTA = "\n".join(
    f">AE00066{i}|TRBV{i}*01|Mus musculus|F|V-REGION|1..10|10 nt|1| | | | |\nacgtacgtac"
    for i in range(_RECORDS)
)
_PAGE = f"<pre>Header field documentation</pre><pre>{_FASTA}</pre>"


class _Response:
    status_code = 200
    text = _PAGE

    def raise_for_status(self) -> None:
        return None


def _tool() -> IMGTTool:
    return IMGTTool({"name": "IMGT_get_germline_gene_fasta"})


def test_record_count_is_the_number_of_fasta_records(monkeypatch) -> None:
    monkeypatch.setattr(
        IMGTTool,
        "_follow_imgt_redirects",
        staticmethod(lambda *args, **kwargs: _Response()),
    )

    result = _tool().run(
        {
            "operation": "get_germline_fasta",
            "gene_type": "TRBV",
            "species": "Mus musculus",
        }
    )

    assert result["status"] == "success"
    data: dict[str, Any] = result["data"]
    assert data["fasta"].count(">") == _RECORDS
    assert data["record_count"] == _RECORDS, (
        "record_count described the five-header preview, not the complete "
        f"FASTA of {_RECORDS} records"
    )
    assert data["first_records_shown"] == 5
    assert len(data["first_records"]) == 5
