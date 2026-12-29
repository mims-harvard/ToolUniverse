"""Say what to do when a tool found nothing because of how a gene was named.

"EGFR" where a UniProt accession belongs came back as "0 domains", "HTTP error:
422" or "HTTP error: 404", and "HER2", which most databases file under ERBB2, as
"0 mutations". None of these tells the reader what went wrong.
"""

import re
import time
from functools import lru_cache
from typing import Any, Dict, List, Optional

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
_GENE_PARAMETER = re.compile(
    r"(\w+_)?gene(s|[12]|_?(symbols?|names?|ids?|list|acronym|input|[ab]))?|gencode_id",
    re.IGNORECASE,
)
_SPECIES_PARAMETER = re.compile(r"species|organism|taxon|taxid|tax_id", re.IGNORECASE)
_HUMAN = re.compile(
    r"human|homo[ _]sapiens|hsa|hg\d\d|(NCBITaxon:)?9606", re.IGNORECASE
)
_ALSO_TAKES_NAMES = re.compile(r"symbol|gene name", re.IGNORECASE)

# A parameter that chooses the namespace the identifier belongs to. When a tool
# has one, no identifier parameter of that tool is of a fixed kind: the kind is
# whatever the caller selected. Bioregistry_resolve_reference, BridgeDb_xrefs
# and resolve_identifier_for_gene_or_protein each document their `identifier`
# with one example per namespace ("'P04637' for UniProt, '17234' for ChEBI,
# '0006915' for GO"), and the first of those examples used to decide the kind:
# a ChEBI lookup that found nothing was answered "'notanid' is not a UniProt
# accession, which identifier needs", and a lookup the caller had explicitly
# scoped to namespace='uniprot' was told its id is not an Ensembl gene ID.
_NAMESPACE_PARAMETER = re.compile(
    r"^(prefix|namespace|source|source_database|target_source|database|db"
    r"|datasource|data_source|registry|system|system_code)$",
    re.IGNORECASE,
)

# A failure that says nothing about the name: no key, a limit, a service down.
_UNRELATED_FAILURE = re.compile(
    r"api[ _-]?key|token|credential|unauthori[sz]ed|forbidden|\b(401|403|429|50[234])\b"
    r"|time[ds]?[ -]?out|rate.?limit|too many requests|connect|unavailable|max retries",
    re.IGNORECASE,
)
# Single values that describe the call rather than something it found.
_ABOUT_THE_CALL = re.compile(
    r"page|limit|size|offset|max_|url|link|source|message|note|status|query|version"
    r"|dataset|species|organism|taxon|operation|description|success|release|endpoint"
    r"|database|build|genome|assembly|search|filter|sort",
    re.IGNORECASE,
)

# After a lookup that failed, MyGene is left alone for this long.
_PAUSE_SECONDS = 60
_no_lookup_before = 0.0


def _found_nothing(result: Any, arguments: Dict[str, Any]) -> bool:
    """An error, or a success that is empty or only repeats the question."""
    if not isinstance(result, dict):
        return False
    if result.get("status") == "error" or result.get("error"):
        reason = f"{result.get('error')} {result.get('status_code') or ''}"
        return not _UNRELATED_FAILURE.search(reason)
    asked = [v if isinstance(v, list) else [v] for v in arguments.values()]
    said = {str(v).strip().lower() for values in asked for v in values}
    data = result.get("data", result)
    if isinstance(data, dict):
        parts = [
            v for v in data.values() if isinstance(v, (list, dict)) and v not in asked
        ]
        single = [
            v
            for key, v in data.items()
            if not isinstance(v, (list, dict))
            and not _ABOUT_THE_CALL.search(key)
            and str(v).strip().lower() not in said
        ]
        return bool(parts) and not any(_holds_something(v) for v in parts + single)
    return data in (None, [])


def _holds_something(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_holds_something(v) for v in value.values())
    return value not in (None, "", 0, [])


def _name_given_for_id(tool_config: Dict[str, Any], arguments: Dict[str, Any]):
    """``(parameter, name, kind)`` of the first id parameter holding a name."""
    properties = (tool_config.get("parameter") or {}).get("properties") or {}
    if any(_NAMESPACE_PARAMETER.match(name) for name in properties):
        return None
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


def _other_species(arguments: Dict[str, Any]) -> bool:
    return any(
        _SPECIES_PARAMETER.search(parameter)
        and value
        and not _HUMAN.fullmatch(str(value).strip())
        for parameter, value in arguments.items()
    )


def _gene_named(arguments: Dict[str, Any]) -> Optional[str]:
    """The one gene name the call asks about, if it is one."""
    for parameter, value in arguments.items():
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        if _GENE_PARAMETER.fullmatch(parameter) and isinstance(value, str):
            name = value.strip()
            is_id = any(form.fullmatch(name) for _, _, form, _ in _KINDS)
            if _GENE_NAME.fullmatch(name) and not is_id:
                return name
    return None


@lru_cache(maxsize=1024)
def _human_genes(name: str) -> List[Dict[str, Any]]:
    """The human genes called ``name``: the one it is the symbol of, else all."""
    import requests  # Only here and below: most processes never look a gene up.

    reply = requests.get(
        _MYGENE,
        params={
            "q": f"symbol:{name} OR alias:{name}",
            "species": "human",
            "fields": "symbol,uniprot.Swiss-Prot,ensembl.gene",
            "size": 20,
        },
        timeout=5,
    )
    reply.raise_for_status()
    genes = [hit for hit in reply.json().get("hits") or [] if hit.get("symbol")]
    # FAS is also an alias of FASN, and MyGene lists FASN first.
    own = [gene for gene in genes if gene["symbol"].upper() == name.upper()]
    return own[:1] or genes


def _look_up(name: str) -> List[Dict[str, Any]]:
    global _no_lookup_before
    import requests

    if time.monotonic() < _no_lookup_before:
        return []
    try:
        return _human_genes(name)
    except (requests.RequestException, ValueError):
        _no_lookup_before = time.monotonic() + _PAUSE_SECONDS
        return []


def _advice(tool_config: Dict[str, Any], arguments: Dict[str, Any]) -> Optional[str]:
    given = _name_given_for_id(tool_config, arguments)
    name = given[1] if given else _gene_named(arguments)
    if not name:
        return None
    genes = [] if _other_species(arguments) else _look_up(name)
    symbols = ", ".join(gene["symbol"] for gene in genes)
    if given is None:
        if not genes or genes[0]["symbol"].upper() == name.upper():
            return None
        if len(genes) > 1:
            return (
                f"'{name}' is not an official human gene symbol, and several genes "
                f"are also called that: {symbols}. Many databases know only the "
                "official symbol; try the one you mean."
            )
        return (
            f"'{name}' is another name of human {symbols}. Many databases know only "
            f"the official symbol; try {symbols}."
        )
    parameter, _, (label, _, _, (source, field)) = given
    advice = f"'{name}' is not {label}, which {parameter} needs."
    if len(genes) > 1:
        return f"{advice} Several human genes are called {name}: {symbols}."
    found = genes[0].get(source) if genes else None
    found = found[0] if isinstance(found, list) and found else found
    identifier = found.get(field) if isinstance(found, dict) else None
    identifier = identifier[0] if isinstance(identifier, list) else identifier
    if identifier:
        advice += f" For human {symbols} it is {identifier}."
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
