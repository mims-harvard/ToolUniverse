"""The spelling databases index an identifier under.

An identifier keeps its meaning whatever case it is typed in, but most
databases compare it as a plain string: ``p04637`` or ``chembl25`` matches
nothing and comes back as an empty answer, which reads as "no data on record".
"""

import re
from typing import Any

# These patterns cannot be anything but the identifier, whatever the parameter
# is called. The whole value must match, so free text is never touched.
_UPPER = re.compile(r"CHEMBL\d+|ENS[A-Z]*[GTPE]\d{11}(\.\d+)?", re.IGNORECASE)
_RSID = re.compile(r"rs\d+", re.IGNORECASE)

# https://www.uniprot.org/help/accession_numbers, with an optional isoform.
# Gene symbols can have this shape (P2ry12 in mouse), so it only applies to a
# parameter that says it takes an accession.
_UNIPROT = re.compile(
    r"([OPQ]\d[A-Z0-9]{3}\d|[A-NR-Z]\d([A-Z][A-Z0-9]{2}\d){1,2})(-\d+)?",
    re.IGNORECASE,
)
_ACCESSION_PARAMETER = re.compile(r"uniprot|accession", re.IGNORECASE)

_VERSIONED_ENSEMBL = re.compile(r"(ENS[A-Z]*[GTPE]\d{11})\.\d+", re.IGNORECASE)


def canonical_spelling(parameter: str, value: Any) -> Any:
    """Return ``value`` as the databases spell it; anything else unchanged."""
    if isinstance(value, list):
        return [canonical_spelling(parameter, item) for item in value]
    if not isinstance(value, str):
        return value
    text = value.strip()
    if _UPPER.fullmatch(text):
        return text.upper()
    if _RSID.fullmatch(text):
        return text.lower()
    if _ACCESSION_PARAMETER.search(parameter) and _UNIPROT.fullmatch(text):
        return text.upper()
    return value


def without_ensembl_version(value: Any) -> Any:
    """``ENSG00000141510.18`` -> ``ENSG00000141510``; anything else unchanged.

    GTEx, GENCODE and TCGA files write the version, and services that index the
    plain id answer a versioned one with nothing. Not applied to every tool:
    some (GTEx, the Ensembl archive) take the version and use it.
    """
    if not isinstance(value, str):
        return value
    match = _VERSIONED_ENSEMBL.fullmatch(value.strip())
    return match.group(1) if match else value
