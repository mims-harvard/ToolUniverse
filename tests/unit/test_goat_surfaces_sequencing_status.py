"""GoaT must surface the fields its own description promises.

GoaT's purpose, in the tool's own words, is to answer "has this species been
sequenced, and how well." The pre-fix wrapper selected only
``assembly_level,assembly_span,genome_size,chromosome_number,ploidy`` and so
dropped two things that are the substance of that promise:

* ``sequencing_status`` -- where the taxon sits in the sequencing pipeline
  (sample_collected, in_progress, insdc_open, ...). This is the direct answer
  to "has it been sequenced"; without it the wrapper left the caller to infer
  status from a null assembly_level, which conflates "not sequenced" with
  "sequenced but not yet in GoaT's assembly columns".
* the contig/scaffold N50 -- the standard assembly-contiguity metrics, i.e.
  "how well" the genome was assembled.

Measured live on 2026-12-13 for Panthera leo: GoaT answers
sequencing_status="insdc_open", contig_n50=77781637, scaffold_n50=147402474.
On origin/main none of these reach the caller.

The call is live; a transient upstream failure skips rather than fails.
"""

import pytest
from tooluniverse import ToolUniverse

pytestmark = pytest.mark.integration

TRANSIENT = ("timed out", "Failed to connect", "HTTP 5", "non-JSON")
LION = "Panthera leo"


@pytest.fixture(scope="module")
def tu():
    instance = ToolUniverse()
    instance.load_tools()
    return instance


def _rows(result):
    if isinstance(result, dict) and result.get("status") == "error":
        err = str(result.get("error", ""))
        if any(t in err for t in TRANSIENT):
            pytest.skip(f"GoaT temporarily unavailable: {err[:80]}")
        pytest.fail(f"unexpected error: {err[:200]}")
    return result["data"]


def test_sequencing_status_reaches_the_caller(tu):
    row = _rows(tu.tools.GoaT_get_species(taxon=LION))[0]
    # The field GoaT exists to provide; dropped on origin/main.
    assert "sequencing_status" in row
    assert row["sequencing_status"] == "insdc_open"


def test_assembly_contiguity_metrics_reach_the_caller(tu):
    row = _rows(tu.tools.GoaT_get_species(taxon=LION))[0]
    # "how well" the genome was assembled: N50s and the assembly date.
    for key in ("contig_n50_bp", "scaffold_n50_bp", "assembly_date"):
        assert key in row, f"{key} dropped"
    assert row["contig_n50_bp"] and int(row["contig_n50_bp"]) > 0
    assert row["scaffold_n50_bp"] and int(row["scaffold_n50_bp"]) > 0
