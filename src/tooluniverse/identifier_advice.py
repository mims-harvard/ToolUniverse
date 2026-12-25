"""Say what to do when a tool found nothing because of how a gene was named.

"EGFR" where a UniProt accession belongs came back as "0 domains", "HTTP error:
422" or "HTTP error: 404", and "HER2", which most databases file under ERBB2, as
"0 mutations". None of these tells the reader what went wrong.
"""

import re
from functools import lru_cache
from typing import Any, Dict, Optional

import requests

_MYGENE = "https://mygene.info/v3/query"
_GENE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,14}")

# Per kind of identifier: what a parameter for it says, the identifier's own
# form, and where MyGene keeps it.
_KINDS = (
    (
        "a UniProt accession",
        re.compile(r"uniprot", re.IGNORECASE),
        re.compile(
            r"([OPQ]\d[A-Z0-9]{3}\d|[A-NR-Z]\d([A-Z][A-Z0-9]{2}\d){1,2})(-\d+)?",
            re.IGNORECASE,
        ),
        ("uniprot", "Swiss-Prot"),
    ),
    (
        "an Ensembl gene ID",
        re.compile(r"ensembl[ _]?(gene )?id|ENSG", re.IGNORECASE),
        re.compile(r"ENS[A-Z]*\d{11}(\.\d+)?", re.IGNORECASE),
        ("ensembl", "gene"),
    ),
)
_ID_PARAMETER = re.compile(
    r"uniprot|accession|protein_id|gene_id|ensembl|qualifier|identifier",
    re.IGNORECASE,
)
_GENE_PARAMETER = re.compile(r"gene|gencode", re.IGNORECASE)
_SPECIES_PARAMETER = re.compile(r"species|organism|taxon|taxid|tax_id", re.IGNORECASE)
_HUMAN = re.compile(
    r"human|homo[ _]sapiens|hsa|hg\d\d|(NCBITaxon:)?9606", re.IGNORECASE
)
_ALSO_TAKES_NAMES = re.compile(r"symbol|gene name", re.IGNORECASE)


def _found_nothing(result: Any, arguments: Dict[str, Any]) -> bool:
    """An error, or a success whose lists are empty or only repeat the question."""
    if not isinstance(result, dict):
        return False
    if result.get("status") == "error" or result.get("error"):
        return True
    asked = [v if isinstance(v, list) else [v] for v in arguments.values()]
    data = result.get("data", result)
    if isinstance(data, dict):
        parts = [
            v for v in data.values() if isinstance(v, (list, dict)) and v not in asked
        ]
        return bool(parts) and not any(_holds_something(v) for v in parts)
    return data in (None, [])


def _holds_something(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_holds_something(v) for v in value.values())
    return value not in (None, "", 0, [])


def _name_given_for_id(tool_config: Dict[str, Any], arguments: Dict[str, Any]):
    """``(parameter, name, kind)`` of the first id parameter holding a name."""
    properties = (tool_config.get("parameter") or {}).get("properties") or {}
    for parameter, value in arguments.items():
        if not (isinstance(value, str) and _GENE_NAME.fullmatch(value.strip())):
            continue
        description = str((properties.get(parameter) or {}).get("description") or "")
        if not _ID_PARAMETER.search(parameter) or _ALSO_TAKES_NAMES.search(description):
            continue
        for kind in _KINDS:
            _, says_so, form, _ = kind
            if says_so.search(f"{parameter} {description}"):
                if not form.fullmatch(value.strip()):
                    return parameter, value.strip(), kind
                break
    return None


def _gene_named(arguments: Dict[str, Any]) -> Optional[str]:
    """The one human gene name the call asks about, if it is one."""
    for parameter, value in arguments.items():
        if _SPECIES_PARAMETER.search(parameter) and value:
            if not _HUMAN.fullmatch(str(value).strip()):
                return None
    for parameter, value in arguments.items():
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        if _GENE_PARAMETER.search(parameter) and isinstance(value, str):
            name = value.strip()
            is_id = any(form.fullmatch(name) for _, _, form, _ in _KINDS)
            if _GENE_NAME.fullmatch(name) and not is_id:
                return name
    return None


@lru_cache(maxsize=1024)
def _human_gene(name: str) -> Dict[str, Any]:
    """MyGene's best human gene called ``name``; ``{}`` when it has none."""
    reply = requests.get(
        _MYGENE,
        params={
            "q": f"symbol:{name} OR alias:{name}",
            "species": "human",
            "fields": "symbol,uniprot.Swiss-Prot,ensembl.gene",
            "size": 1,
        },
        timeout=5,
    )
    reply.raise_for_status()
    hits = reply.json().get("hits") or [{}]
    return hits[0]


def _advice(tool_config: Dict[str, Any], arguments: Dict[str, Any]) -> Optional[str]:
    given = _name_given_for_id(tool_config, arguments)
    name = given[1] if given else _gene_named(arguments)
    if not name:
        return None
    try:
        gene = _human_gene(name)
    except (requests.RequestException, ValueError):
        gene = {}
    symbol = gene.get("symbol")
    if given is None:
        if not symbol or symbol.upper() == name.upper():
            return None
        return (
            f"'{name}' is another name of human {symbol}. Many databases know only "
            f"the official symbol; try {symbol}."
        )
    parameter, _, (label, _, _, (source, field)) = given
    advice = f"'{name}' is not {label}, which {parameter} needs."
    found = gene.get(source)
    found = found[0] if isinstance(found, list) and found else found
    identifier = found.get(field) if isinstance(found, dict) else None
    identifier = identifier[0] if isinstance(identifier, list) else identifier
    if identifier:
        advice += f" For human {symbol} it is {identifier}."
    return advice


def with_identifier_advice(
    tool_config: Optional[Dict[str, Any]], arguments: Any, result: Any
) -> Any:
    """Add to a failed or empty ``result`` that the gene's name is the reason.

    The identifier or official symbol is named, not used: the caller may mean
    another species. Results that found something are returned as they are.
    """
    if (
        not tool_config
        or not isinstance(arguments, dict)
        or not _found_nothing(result, arguments)
    ):
        return result
    advice = _advice(tool_config, arguments)
    if advice is None:
        return result
    if isinstance(result.get("error"), str):
        return {**result, "error": f"{advice} ({result['error']})"}
    metadata = result.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}
    if isinstance(metadata.get("note"), str):
        advice = f"{advice} {metadata['note']}"
    return {**result, "metadata": {**metadata, "note": advice}}
