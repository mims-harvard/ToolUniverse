"""Guard: FDA_get_drug_label surfaces the standard SPL clinical sections it
advertises, not a subset that silently drops whole numbered sections.

FDA_get_drug_label's description promises "the complete FDA-approved prescribing
information" and "all clinical sections," and names "pharmacokinetics" among the
sections it returns. The extraction returned a fixed subset that dropped, whole:

  * overdosage (SPL section 10)              -- 85,119 labels, measured live
  * clinical_studies (SPL section 14)        -- 47,407 labels
  * nonclinical_toxicology (SPL section 13)  -- 42,453 labels

and had no field for the promised pharmacokinetics (SPL 12.3, exposed as its own
openFDA field on 51,757 labels) or its sibling pharmacodynamics (12.2). None of
these is part of any section the tool already returned, so each was a genuine
whole-section loss reported alongside ``truncated: false``.

``_extract_label`` is a pure function of a raw openFDA record, so the guard is
deterministic and needs no network. RED on the pre-fix extraction (the keys are
absent); GREEN once every section is read.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.fda_label_tool import _extract_label

pytestmark = pytest.mark.unit

# response key -> why it is the substance of "complete prescribing information"
REQUIRED_SECTIONS = {
    "overdosage": "SPL 10 overdose management, its own numbered section",
    "clinical_studies": "SPL 14, the trials supporting the indications",
    "nonclinical_toxicology": "SPL 13 carcinogenesis/mutagenesis/fertility",
    "pharmacokinetics": "SPL 12.3, named in the tool's own description",
    "pharmacodynamics": "SPL 12.2, sibling of the already-returned MoA",
}

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/openfda_label_tools.json"
)


def _raw_label():
    """A raw openFDA record that carries every section, each as its own field."""
    return {
        "id": "spl-123",
        "openfda": {"brand_name": ["DEMO"], "generic_name": ["demodrug"]},
        "indications_and_usage": ["1 INDICATIONS AND USAGE demo"],
        "clinical_pharmacology": ["12 CLINICAL PHARMACOLOGY demo"],
        "overdosage": ["10 OVERDOSAGE signs, symptoms, antidote"],
        "clinical_studies": ["14 CLINICAL STUDIES trial 1, trial 2"],
        "nonclinical_toxicology": ["13 NONCLINICAL TOXICOLOGY carcinogenesis"],
        "pharmacokinetics": ["12.3 PHARMACOKINETICS absorption, half-life"],
        "pharmacodynamics": ["12.2 PHARMACODYNAMICS exposure-response"],
    }


def test_extract_surfaces_every_required_section():
    record, _truncated = _extract_label(_raw_label(), max_chars=None)
    missing = [key for key in REQUIRED_SECTIONS if not record.get(key)]
    assert not missing, f"FDA_get_drug_label still drops whole sections: {missing}"


def test_both_label_tools_declare_the_sections_in_their_schema():
    """The sections a label tool returns are declared in its return_schema."""
    configs = {c["name"]: c for c in json.loads(_CONFIG.read_text())}
    for name in ("FDA_get_drug_label", "FDA_search_drug_labels"):
        schema = configs[name]["return_schema"]["oneOf"][0]
        props = schema.get("properties") or schema["items"]["properties"]
        missing = [key for key in REQUIRED_SECTIONS if key not in props]
        assert not missing, f"{name} return_schema omits: {missing}"
