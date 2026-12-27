# omnipath_tool.py
"""
OmniPath API tool for ToolUniverse.

OmniPath is the largest integrated database of intra- and intercellular
signaling knowledge. It combines data from 100+ resources including
CellPhoneDB, CellChatDB, CellTalkDB, SIGNOR, KEGG, Reactome, and more.

Provides access to:
- Ligand-receptor interactions (cell-cell communication)
- Intercellular role annotations (ligand/receptor classification)
- Signaling pathway interactions (directed, signed PPI)
- Protein complex compositions
- Cell communication annotations (from CellPhoneDB/CellChatDB/etc.)
- Enzyme-substrate (PTM) relationships

API: https://omnipathdb.org/
No authentication required. JSON format supported.
"""

import re

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

OMNIPATH_BASE_URL = "https://omnipathdb.org"


def _omnipath_references(item):
    """The publications behind an OmniPath record, as a list.

    OmniPath answers `references` as one semicolon-joined string of
    `<resource>:<pmid>` pairs -- "TRIP:11290752;TRIP:11983166;TRIP:12601176".
    `sources` names the databases that assert the interaction and was carried;
    the papers behind them were not, so a signalling edge arrived with its
    curation_effort (3) and nothing to read. One query for TF-target
    interactions dropped 1,070 of them.
    """
    raw = item.get("references")
    if not raw:
        return []
    if isinstance(raw, list):
        parts = [str(part) for part in raw]
    else:
        parts = str(raw).split(";")
    return [part.strip() for part in parts if part.strip()]


# UniProt's published accession pattern, optionally with an isoform suffix.
_UNIPROT_RE = re.compile(
    r"^([OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9]([A-Z][A-Z0-9]{2}[0-9]){1,2})(-\d+)?$"
)

_GENE_PARAMS = (
    "partners",
    "sources",
    "targets",
    "proteins",
    "enzymes",
    "substrates",
    "tf_gene",
    "target_gene",
)


def _with_species_casing(names: str, organisms: Any) -> str:
    """Add the casing the species' symbols are written in.

    OmniPath matches symbols by exact case and answers an empty list otherwise:
    'EGFR' finds nothing in mouse, 'egfr' nothing in human.
    """
    rodent = str(organisms or "9606") in ("10090", "10116")
    forms: list = []
    for name in (part.strip() for part in names.split(",")):
        if not name:
            continue
        forms.append(name)
        if not _UNIPROT_RE.match(name) and re.match(r"^[A-Za-z][A-Za-z0-9.-]*$", name):
            forms.append(name.capitalize() if rodent else name.upper())
    return ",".join(dict.fromkeys(forms))


def _mode_of_regulation(item: Dict[str, Any]) -> int:
    """+1 activation, -1 repression, 0 unknown or in conflict.

    A pair reported both ways carries both flags; OmniPath's consensus says
    which one the evidence supports.
    """
    for up, down in (
        ("is_stimulation", "is_inhibition"),
        ("consensus_stimulation", "consensus_inhibition"),
    ):
        stimulates, inhibits = bool(item.get(up)), bool(item.get(down))
        if stimulates != inhibits:
            return 1 if stimulates else -1
        if not stimulates:
            return 0
    return 0


@register_tool("OmniPathTool")
class OmniPathTool(BaseTool):
    """
    Tool for querying OmniPath intercellular and intracellular signaling data.

    OmniPath integrates 100+ databases covering:
    - Ligand-receptor interactions (14,000+ pairs)
    - Intercellular communication roles
    - Signaling pathway interactions
    - Protein complexes (22,000+)
    - Cell communication annotations
    - Enzyme-substrate relationships

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "ligand_receptor")

    # Gene-name parameters OmniPath takes as a comma-separated string.
    _LIST_LIKE_PARAMS = (
        "partners",
        "sources",
        "targets",
        "proteins",
        "enzymes",
        "substrates",
        "tf_gene",
        "target_gene",
        "databases",
        "datasets",
        "types",
        "categories",
        "entity_types",
    )

    @classmethod
    def _flatten_list_arguments(cls, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Accept ["EGFR"] as well as "EGFR".

        The sibling interactome tool (humanbase_ppi_analysis) takes a list and
        refuses a string, so an agent moving between them reliably gets one of
        the two wrong. Joining here costs nothing and removes the round trip.
        """
        flattened = dict(arguments)
        for key in cls._LIST_LIKE_PARAMS:
            value = flattened.get(key)
            if isinstance(value, (list, tuple)):
                parts = [str(item).strip() for item in value if str(item).strip()]
                flattened[key] = ",".join(parts) if parts else None
        for key in _GENE_PARAMS:
            if isinstance(flattened.get(key), str):
                flattened[key] = _with_species_casing(
                    flattened[key], flattened.get("organisms")
                )
        return flattened

    @staticmethod
    def _cut(rows: list, limit: Any, metadata: Dict[str, Any], total_key: str) -> list:
        """The first ``limit`` rows; ``metadata`` gets the true total and a flag."""
        metadata[total_key] = len(rows)
        kept = rows[: int(limit)] if limit else rows
        metadata["returned"] = len(kept)
        metadata["truncated"] = len(kept) < len(rows)
        return kept

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the OmniPath API call."""
        try:
            return self._query(self._flatten_list_arguments(arguments))
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"OmniPath API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to OmniPath API at omnipathdb.org",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"OmniPath API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying OmniPath: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate OmniPath endpoint."""
        if self.endpoint == "ligand_receptor":
            return self._get_ligand_receptor(arguments)
        elif self.endpoint == "intercell":
            return self._get_intercell(arguments)
        elif self.endpoint == "signaling":
            return self._get_signaling(arguments)
        elif self.endpoint == "complexes":
            return self._get_complexes(arguments)
        elif self.endpoint == "annotations":
            return self._get_annotations(arguments)
        elif self.endpoint == "annotation_resource_geneset":
            return self._get_annotation_resource_geneset(arguments)
        elif self.endpoint == "enz_sub":
            return self._get_enzyme_substrate(arguments)
        elif self.endpoint == "tf_target":
            return self._get_tf_target_interactions(arguments)
        elif self.endpoint == "dorothea":
            return self._get_dorothea_regulon(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _make_request(self, path: str, params: Dict[str, Any]) -> Any:
        """Make an HTTP request to OmniPath API."""
        url = f"{OMNIPATH_BASE_URL}/{path}"
        # Always request JSON format
        params["format"] = "json"
        response = requests.get(url, params=params, timeout=self.timeout)
        # Check for OmniPath text error responses
        if response.headers.get("content-type", "").startswith("text/plain"):
            text = response.text.strip()
            if (
                "not entirely good" in text.lower()
                or "unknown argument" in text.lower()
            ):
                raise ValueError(f"OmniPath API error: {text[:200]}")
        response.raise_for_status()
        data = response.json()
        # A refused argument can also come as [["Something is not entirely good..."]].
        if data and isinstance(data, list) and isinstance(data[0], list):
            raise ValueError(f"OmniPath API error: {str(data[0][:1])[:400]}")
        return data

    def _get_ligand_receptor(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get ligand-receptor interactions from the ligrecextra dataset."""
        params = {
            "genesymbols": "yes",
            "fields": "sources,references,curation_effort,type",
            "datasets": "ligrecextra",
        }

        # Add protein filters
        if arguments.get("partners"):
            params["partners"] = arguments["partners"]
        if arguments.get("sources"):
            params["sources"] = arguments["sources"]
        if arguments.get("targets"):
            params["targets"] = arguments["targets"]
        if arguments.get("databases"):
            params["databases"] = arguments["databases"]
        if arguments.get("organisms"):
            params["organisms"] = str(arguments["organisms"])

        # Must have at least one protein filter
        if not any(arguments.get(k) for k in ["partners", "sources", "targets"]):
            return {
                "status": "error",
                "error": "At least one of 'partners', 'sources', or 'targets' is required to query ligand-receptor interactions.",
            }

        data = self._make_request("interactions/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        interactions = []
        for item in data:
            interactions.append(
                {
                    "source_uniprot": item.get("source"),
                    "target_uniprot": item.get("target"),
                    "source_genesymbol": item.get("source_genesymbol"),
                    "target_genesymbol": item.get("target_genesymbol"),
                    "is_directed": bool(item.get("is_directed", 0)),
                    "is_stimulation": bool(item.get("is_stimulation", 0)),
                    "is_inhibition": bool(item.get("is_inhibition", 0)),
                    # The /interactions endpoint returns these for every row
                    # (the sibling signaling tool already surfaces them). They
                    # are the directionality/sign the description promises:
                    # is_directed says a direction is known, consensus_direction
                    # says the databases agree on it. Dropping them left a
                    # caller unable to tell a resolved ligand->receptor edge
                    # from a merely-asserted one.
                    "consensus_direction": bool(item.get("consensus_direction", 0)),
                    "consensus_stimulation": bool(item.get("consensus_stimulation", 0)),
                    "consensus_inhibition": bool(item.get("consensus_inhibition", 0)),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                    "curation_effort": item.get("curation_effort"),
                    "type": item.get("type"),
                }
            )

        # Sort by curation effort (most curated first)
        interactions.sort(key=lambda x: x.get("curation_effort") or 0, reverse=True)

        metadata: Dict[str, Any] = {}
        interactions = self._cut(
            interactions, arguments.get("limit"), metadata, "total_interactions"
        )

        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "source": "OmniPath (omnipathdb.org)",
                "dataset": "ligrecextra",
                **metadata,
                "description": "Ligand-receptor interactions from CellPhoneDB, CellChatDB, CellTalkDB, and 20+ databases",
            },
        }

    def _get_intercell(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get intercellular communication role annotations."""
        params = {}

        if arguments.get("proteins"):
            params["proteins"] = arguments["proteins"]
        if arguments.get("categories"):
            params["categories"] = arguments["categories"]
        if arguments.get("scope"):
            params["scope"] = arguments["scope"]
        if arguments.get("transmitter") is not None:
            params["transmitter"] = "yes" if arguments["transmitter"] else "no"
        if arguments.get("receiver") is not None:
            params["receiver"] = "yes" if arguments["receiver"] else "no"
        if arguments.get("secreted") is not None:
            params["secreted"] = "yes" if arguments["secreted"] else "no"
        limit = arguments.get("limit")
        # Only an unbounded query lets OmniPath do the cutting: a category such as
        # "ligand" is large, and the row past the limit shows whether more exist.
        if limit:
            params["limit"] = str(int(limit) + 1)

        data = self._make_request("intercell/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        results = []
        for item in data:
            results.append(
                {
                    "uniprot": item.get("uniprot"),
                    "genesymbol": item.get("genesymbol"),
                    "category": item.get("category"),
                    "parent": item.get("parent"),
                    "database": item.get("database"),
                    "scope": item.get("scope"),
                    "aspect": item.get("aspect"),
                    # Whether the row is about a protein, a complex or a
                    # miRNA, and which kind of resource asserted the role.
                    "entity_type": item.get("entity_type"),
                    "source": item.get("source"),
                    "consensus_score": item.get("consensus_score"),
                    "transmitter": item.get("transmitter", False),
                    "receiver": item.get("receiver", False),
                    "secreted": item.get("secreted", False),
                    "plasma_membrane_transmembrane": item.get(
                        "plasma_membrane_transmembrane", False
                    ),
                    # The description promises peripheral locational annotation
                    # ("secreted/transmembrane/peripheral"). OmniPath returns
                    # it on every intercell row; without it a peripheral
                    # membrane protein read as transmembrane=false with no way
                    # to see it is peripheral at all.
                    "plasma_membrane_peripheral": item.get(
                        "plasma_membrane_peripheral", False
                    ),
                }
            )

        truncated = bool(limit) and len(results) > int(limit)
        if truncated:
            results = results[: int(limit)]

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "OmniPath Intercell (omnipathdb.org)",
                "total_annotations": None if truncated else len(results),
                "returned": len(results),
                "truncated": truncated,
                "description": "Intercellular communication role annotations from 40+ databases",
            },
        }

    def _get_signaling(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get intracellular signaling pathway interactions."""
        datasets = arguments.get("datasets") or "omnipath"
        params = {
            "genesymbols": "yes",
            "fields": "sources,references,curation_effort,type",
            "datasets": datasets,
        }

        if arguments.get("partners"):
            params["partners"] = arguments["partners"]
        if arguments.get("sources"):
            params["sources"] = arguments["sources"]
        if arguments.get("targets"):
            params["targets"] = arguments["targets"]
        if arguments.get("directed") is not None:
            params["directed"] = "yes" if arguments["directed"] else "no"
        if arguments.get("signed") is not None:
            params["signed"] = "yes" if arguments["signed"] else "no"
        if arguments.get("organisms"):
            params["organisms"] = str(arguments["organisms"])

        if not any(arguments.get(k) for k in ["partners", "sources", "targets"]):
            return {
                "status": "error",
                "error": "At least one of 'partners', 'sources', or 'targets' is required to query signaling interactions.",
            }

        data = self._make_request("interactions/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        interactions = []
        for item in data:
            interactions.append(
                {
                    "source_uniprot": item.get("source"),
                    "target_uniprot": item.get("target"),
                    "source_genesymbol": item.get("source_genesymbol"),
                    "target_genesymbol": item.get("target_genesymbol"),
                    "is_directed": bool(item.get("is_directed", 0)),
                    "is_stimulation": bool(item.get("is_stimulation", 0)),
                    "is_inhibition": bool(item.get("is_inhibition", 0)),
                    "consensus_direction": bool(item.get("consensus_direction", 0)),
                    "consensus_stimulation": bool(item.get("consensus_stimulation", 0)),
                    "consensus_inhibition": bool(item.get("consensus_inhibition", 0)),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                    "curation_effort": item.get("curation_effort"),
                    "type": item.get("type"),
                }
            )

        interactions.sort(key=lambda x: x.get("curation_effort") or 0, reverse=True)

        metadata: Dict[str, Any] = {}
        interactions = self._cut(
            interactions, arguments.get("limit"), metadata, "total_interactions"
        )

        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "source": "OmniPath (omnipathdb.org)",
                "datasets": datasets,
                **metadata,
            },
        }

    def _get_complexes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get protein complex compositions."""
        proteins = arguments.get("proteins", "")
        if not proteins:
            return {
                "status": "error",
                "error": "proteins parameter is required (UniProt accession(s), e.g., P01137)",
            }

        # /complexes knows accessions only and answers a symbol with nothing.
        symbols = [p for p in proteins.split(",") if not _UNIPROT_RE.match(p)]
        resolved: Dict[str, list] = {}
        unknown: list = []
        if symbols:
            named = self._make_request(
                "annotations/",
                {"proteins": ",".join(symbols), "databases": "HGNC,UniProt_location"},
            )
            # One gene can have several proteins: CDKN2A is P42771 and Q8N726.
            for row in named:
                if row.get("entity_type") == "protein" and row.get("genesymbol"):
                    found = resolved.setdefault(row["genesymbol"], [])
                    if row["uniprot"] not in found:
                        found.append(row["uniprot"])
            known = {symbol.upper() for symbol in resolved}
            unknown = [p for p in symbols if p.upper() not in known]
            accessions = [p for p in proteins.split(",") if p not in symbols]
            accessions += [acc for found in resolved.values() for acc in found]
            if unknown and not accessions:
                return {
                    "status": "error",
                    "error": (
                        f"No UniProt accession found for {', '.join(unknown)}; "
                        "pass UniProt accession(s), e.g. P01137."
                    ),
                }
            proteins = ",".join(dict.fromkeys(accessions))

        params = {"proteins": proteins}
        if arguments.get("databases"):
            params["databases"] = arguments["databases"]

        data = self._make_request("complexes/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        complexes = []
        for item in data:
            complexes.append(
                {
                    "name": item.get("name"),
                    "components": item.get("components"),
                    "components_genesymbols": item.get("components_genesymbols"),
                    "stoichiometry": item.get("stoichiometry"),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                    "identifiers": item.get("identifiers"),
                }
            )

        return {
            "status": "success",
            "data": complexes,
            "metadata": {
                "source": "OmniPath Complexes (omnipathdb.org)",
                "query_proteins": proteins,
                **({"resolved_gene_symbols": resolved} if resolved else {}),
                **({"unresolved_gene_symbols": unknown} if unknown else {}),
                "total_complexes": len(complexes),
                "description": "Protein complexes from CORUM, CellPhoneDB, ComplexPortal, and other databases",
            },
        }

    def _get_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get cell communication annotations from CellPhoneDB, CellChatDB, etc."""
        proteins = arguments.get("proteins", "")
        if not proteins:
            return {
                "status": "error",
                "error": "proteins parameter is required (UniProt accession(s) or gene symbol(s))",
            }

        databases = arguments.get("databases") or "CellPhoneDB,CellChatDB"

        params = {
            "proteins": proteins,
            "databases": databases,
        }

        data = self._make_request("annotations/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        annotations = []
        for item in data:
            annotations.append(
                {
                    "uniprot": item.get("uniprot"),
                    "genesymbol": item.get("genesymbol"),
                    "entity_type": item.get("entity_type"),
                    "source": item.get("source"),
                    "label": item.get("label"),
                    "value": item.get("value"),
                    "record_id": item.get("record_id"),
                }
            )

        return {
            "status": "success",
            "data": annotations,
            "metadata": {
                "source": "OmniPath Annotations (omnipathdb.org)",
                "databases_queried": databases,
                "total_annotations": len(annotations),
            },
        }

    def _get_annotation_resource_geneset(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Retrieve the full annotated gene/protein SET for an OmniPath annotation
        resource, with NO protein filter (resource-wide reverse lookup).

        Calls /annotations?resources=<X> with no 'proteins' argument, returning the
        entire membership of any OmniPath annotation resource (80+ available), e.g.
        all cell-surface proteins (Surfaceome), all kinases (kinase.com), all
        transcription factors (TFcensus), all phosphatases (Phosphatome), or all
        CancerGeneCensus driver genes. Records are returned in long format (one
        label/value pair per row); this method also groups them per protein.
        """
        resource = arguments.get("resource") or arguments.get("resources")
        if not resource:
            return {
                "status": "error",
                "error": (
                    "'resource' is required: the OmniPath annotation resource whose "
                    "full gene/protein set to retrieve (e.g., 'CancerGeneCensus', "
                    "'Surfaceome', 'TFcensus', 'kinase.com', 'Phosphatome')."
                ),
            }

        params = {"resources": resource}
        if arguments.get("entity_types"):
            params["entity_types"] = arguments["entity_types"]

        data = self._make_request("annotations/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        # Long-format rows -> group label/value pairs per (uniprot, genesymbol)
        grouped: Dict[Any, Dict[str, Any]] = {}
        order = []
        for item in data:
            uniprot = item.get("uniprot")
            genesymbol = item.get("genesymbol")
            key = (uniprot, genesymbol)
            if key not in grouped:
                grouped[key] = {
                    "uniprot": uniprot,
                    "genesymbol": genesymbol,
                    "entity_type": item.get("entity_type"),
                    "annotations": {},
                    "_records": {},
                }
                order.append(key)
            label = item.get("label")
            value = item.get("value")
            if label is not None:
                grouped[key]["annotations"][label] = value
                record = grouped[key]["_records"].setdefault(item.get("record_id"), {})
                record[label] = value

        members = [grouped[k] for k in order]
        for member in members:
            # Several annotations of one protein (four pathways, three tissues)
            # cannot share one label/value object: list them all.
            records = list(member.pop("_records").values())
            if len(records) > 1:
                member["annotation_records"] = records

        if not members:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "OmniPath Annotations (omnipathdb.org)",
                    "resource": resource,
                    "total_members": 0,
                    "total_records": 0,
                    "note": (
                        f"No annotations returned for resource '{resource}'. The "
                        "resource name may be misspelled or unavailable. Verify the "
                        "exact name via https://omnipathdb.org/queries/annotations "
                        "(examples: CancerGeneCensus, Surfaceome, TFcensus, "
                        "kinase.com, Phosphatome, TFcensus)."
                    ),
                },
            }

        return {
            "status": "success",
            "data": members,
            "metadata": {
                "source": "OmniPath Annotations (omnipathdb.org)",
                "resource": resource,
                "total_members": len(members),
                "total_records": len(data),
                "description": (
                    "Full annotated gene/protein set (resource-wide membership) for "
                    f"the OmniPath annotation resource '{resource}'. Each member lists "
                    "its label/value annotations from that resource."
                ),
            },
        }

    def _get_enzyme_substrate(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get enzyme-substrate (PTM) interactions."""
        params = {
            "genesymbols": "yes",
            "fields": "sources,references",
        }

        if arguments.get("enzymes"):
            params["enzymes"] = arguments["enzymes"]
        if arguments.get("substrates"):
            params["substrates"] = arguments["substrates"]
        if arguments.get("types"):
            params["types"] = arguments["types"]
        if arguments.get("organisms"):
            params["organisms"] = str(arguments["organisms"])

        if not any(arguments.get(k) for k in ["enzymes", "substrates"]):
            return {
                "status": "error",
                "error": "At least one of 'enzymes' or 'substrates' is required.",
            }

        data = self._make_request("enz_sub/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        results = []
        for item in data:
            results.append(
                {
                    "enzyme_uniprot": item.get("enzyme"),
                    "substrate_uniprot": item.get("substrate"),
                    "enzyme_genesymbol": item.get("enzyme_genesymbol"),
                    "substrate_genesymbol": item.get("substrate_genesymbol"),
                    "residue_type": item.get("residue_type"),
                    "residue_offset": item.get("residue_offset"),
                    "modification": item.get("modification"),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                }
            )

        metadata: Dict[str, Any] = {}
        results = self._cut(results, arguments.get("limit"), metadata, "total_ptms")

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "OmniPath Enzyme-Substrate (omnipathdb.org)",
                **metadata,
                "description": "PTM data from PhosphoSite, phosphoELM, dbPTM, SIGNOR, and other databases",
            },
        }

    def _get_tf_target_interactions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tf_gene = arguments.get("tf_gene")
        target_gene = arguments.get("target_gene")
        confidence_level = arguments.get("confidence_level")

        if not tf_gene and not target_gene:
            return {
                "status": "error",
                "error": "At least one of 'tf_gene' or 'target_gene' is required",
            }

        params = {
            "genesymbols": "yes",
            # dorothea_level must be requested explicitly: OmniPath only
            # includes a field in the response when it's named here, so
            # without it every item.get("dorothea_level") was None and the
            # confidence_level filter below never had anything to compare
            # against. The API also answers it as a *list* of letters (a
            # TF-target pair can have evidence at more than one level, e.g.
            # ["A", "D"]), not a single string -- confirmed live for TP53.
            "fields": "sources,references,curation_effort,type,dorothea_level",
            "datasets": "dorothea,collectri",
        }

        if tf_gene:
            params["sources"] = tf_gene
        if target_gene:
            params["targets"] = target_gene

        data = self._make_request("interactions/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        interactions = []
        for item in data:
            dorothea_levels = item.get("dorothea_level") or []
            if (
                confidence_level
                and dorothea_levels
                and confidence_level not in dorothea_levels
            ):
                continue

            interactions.append(
                {
                    "tf_uniprot": item.get("source"),
                    "target_uniprot": item.get("target"),
                    "tf_genesymbol": item.get("source_genesymbol"),
                    "target_genesymbol": item.get("target_genesymbol"),
                    "is_stimulation": bool(item.get("is_stimulation", 0)),
                    "is_inhibition": bool(item.get("is_inhibition", 0)),
                    "dorothea_level": dorothea_levels,
                    "type": item.get("type"),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                    "curation_effort": item.get("curation_effort"),
                }
            )

        interactions.sort(key=lambda x: x.get("curation_effort") or 0, reverse=True)

        metadata: Dict[str, Any] = {}
        if confidence_level:
            unrated = sum(1 for row in interactions if not row["dorothea_level"])
            metadata["interactions_without_dorothea_level"] = unrated
            if unrated:
                metadata["note"] = (
                    f"{unrated} of these pairs come from CollecTRI, which has no "
                    "A-E grade; they are kept, with an empty dorothea_level, "
                    "whatever confidence_level is asked for."
                )
        interactions = self._cut(
            interactions, arguments.get("limit"), metadata, "total_interactions"
        )

        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "source": "OmniPath DoRothEA + CollecTRI (omnipathdb.org)",
                **metadata,
                "description": "TF-target interactions from DoRothEA and CollecTRI regulons",
            },
        }

    def _get_dorothea_regulon(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tf_gene = arguments.get("tf_gene")
        if not tf_gene:
            return {
                "status": "error",
                "error": "'tf_gene' is required for DoRothEA regulon query",
            }

        confidence_levels = arguments.get("confidence_levels")

        params = {
            "genesymbols": "yes",
            # dorothea_level must be explicitly requested or OmniPath omits it,
            # which previously made every confidence_levels filter match nothing
            # (Feature-4C-2).
            "fields": "sources,references,curation_effort,type,dorothea_level",
            "datasets": "dorothea",
            "sources": tf_gene,
        }

        data = self._make_request("interactions/", params)

        if not isinstance(data, list):
            return {
                "status": "error",
                "error": f"Unexpected response format from OmniPath: {type(data)}",
            }

        interactions = []
        for item in data:
            # OmniPath returns dorothea_level as a list of confidence-level codes
            # (an interaction can be tagged at multiple levels, e.g. ["A", "D"]),
            # not a single scalar string.
            raw_level = item.get("dorothea_level")
            if isinstance(raw_level, list):
                level_set = {lvl for lvl in raw_level if lvl}
            elif raw_level:
                level_set = {raw_level}
            else:
                level_set = set()

            if confidence_levels:
                requested = {
                    level.strip()
                    for level in confidence_levels.split(",")
                    if level.strip()
                }
                if not level_set & requested:
                    continue

            interactions.append(
                {
                    "tf_genesymbol": item.get("source_genesymbol"),
                    "target_genesymbol": item.get("target_genesymbol"),
                    "target_uniprot": item.get("target"),
                    "mor": _mode_of_regulation(item),
                    "is_stimulation": bool(item.get("is_stimulation", 0)),
                    "is_inhibition": bool(item.get("is_inhibition", 0)),
                    "dorothea_level": sorted(level_set) if level_set else None,
                    # The regulon rows named the TF by symbol only; the
                    # accession is what joins them to a protein-level source.
                    "tf_uniprot": item.get("source"),
                    "type": item.get("type"),
                    "sources": item.get("sources", []),
                    "references": _omnipath_references(item),
                    "curation_effort": item.get("curation_effort"),
                }
            )

        interactions.sort(key=lambda x: x.get("curation_effort") or 0, reverse=True)

        by_level = {}
        for i in interactions:
            levels = i.get("dorothea_level") or ["unknown"]
            for lvl in levels:
                by_level.setdefault(lvl, []).append(i)

        metadata: Dict[str, Any] = {}
        interactions = self._cut(
            interactions, arguments.get("limit"), metadata, "total_targets"
        )

        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "source": "OmniPath DoRothEA (omnipathdb.org)",
                "tf_gene": tf_gene,
                **metadata,
                "by_confidence_level": {k: len(v) for k, v in by_level.items()},
                "description": "DoRothEA regulon with mode of regulation (MoR): +1=activation, -1=repression",
            },
        }
