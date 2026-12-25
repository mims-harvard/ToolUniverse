"""Say what to do when a tool that needs an identifier was given a gene name.

"EGFR" where a UniProt accession belongs came back as "0 domains", "HTTP error:
422" or "HTTP error: 404", none of which tells the reader what went wrong.
"""

import re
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
_ALSO_TAKES_NAMES = re.compile(r"symbol|gene name", re.IGNORECASE)


def _found_nothing(result: Any, arguments: Dict[str, Any]) -> bool:
    """An error, or a success whose lists are empty or only repeat the question."""
    if not isinstance(result, dict):
        return False
    if result.get("status") == "error" or result.get("error"):
        return True
    data = result.get("data", result)
    if isinstance(data, dict):
        asked = [[v] for v in arguments.values()]
        parts = [
            v for v in data.values() if isinstance(v, (list, dict)) and v not in asked
        ]
        return bool(parts) and not any(parts)
    return data in (None, [])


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


def _human_identifier(name: str, path: tuple) -> Optional[tuple]:
    """``(official symbol, identifier)`` of the human gene called ``name``."""
    try:
        reply = requests.get(
            _MYGENE,
            params={
                "q": f"symbol:{name} OR alias:{name}",
                "species": "human",
                "fields": f"symbol,{'.'.join(path)}",
                "size": 1,
            },
            timeout=5,
        )
        reply.raise_for_status()
        gene = reply.json()["hits"][0]
        found = gene[path[0]]
        found = found[0] if isinstance(found, list) else found
        found = found[path[1]]
        return gene["symbol"], found[0] if isinstance(found, list) else found
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return None


def with_identifier_advice(
    tool_config: Optional[Dict[str, Any]], arguments: Any, result: Any
) -> Any:
    """Add to a failed or empty ``result`` that a name was given for an id.

    The human identifier is named, not used: the caller may mean another
    species. Results that found something are returned as they are.
    """
    if (
        not tool_config
        or not isinstance(arguments, dict)
        or not _found_nothing(result, arguments)
    ):
        return result
    given = _name_given_for_id(tool_config, arguments)
    if given is None:
        return result
    parameter, name, (label, _, _, path) = given
    advice = f"'{name}' is not {label}, which {parameter} needs."
    human = _human_identifier(name, path)
    if human:
        symbol, identifier = human
        advice += f" For human {symbol} it is {identifier}."
    if isinstance(result.get("error"), str):
        return {**result, "error": f"{advice} ({result['error']})"}
    metadata = result.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}
    if isinstance(metadata.get("note"), str):
        advice = f"{advice} {metadata['note']}"
    return {**result, "metadata": {**metadata, "note": advice}}
