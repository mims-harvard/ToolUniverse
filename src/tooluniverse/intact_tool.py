"""
IntAct Molecular Interaction Database Tool

This tool provides access to the IntAct database for protein-protein interactions,
molecular interactions, and interaction evidence.
"""

import re
from collections import Counter

import requests
from typing import Any, Dict, List, Optional, Tuple
from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .species_forms import TAXID, TAXID_OR_NAME, species_params, with_strains
from .tool_registry import register_tool

# The EBI Search domain these tools read. `intact` cannot page: for P04637
# (942 hits) it answers start=0/1/5 with HTTP 200 and start=20/25/50 with HTTP
# 500. `intact-interactions` answers start 0, 25, 50, 100, 500 and 900 with 200
# and, measured against the whole 942-entry list, serves exactly the rows at
# that offset; start=1000 is a 400. The two domains report the same hitCount
# for every query tried (BRCA1 1432, P04637 942, TP53 1755, insulin 6620) and
# the same entry shape, and `intact` already labels every entry it serves
# "source": "intact-interactions".
_EBI_SEARCH_DOMAIN = "https://www.ebi.ac.uk/ebisearch/ws/rest/intact-interactions"

# EBI Search serves at most 1000 entries in one answer (start=1000 is a 400),
# and the service still now and then answers one request with the body of
# another: measured 2026-12-28, size=5&start=5 came back with 10 entries
# (rows 0-9), size=5&start=10 with 15, and one of three identical
# start=0&size=25 calls with 5 entries beside the real hitCount of 942. So
# every page past the first is still cut locally out of one start=0 request,
# and a short answer is asked for again, which is proof against both.
_EBI_SEARCH_MAX_SIZE = 1000

# How many interactions are read to decide which interactor a name means. In the
# first 10 for human CDKN2A only p14ARF appears, and p16 not.
_READ_FOR_A_NAME = 100


# The tools that take an interactor: accession, IntAct id or name.
_BY_INTERACTOR = (
    "intact_get_interactor",
    "intact_get_interactions",
    "intact_get_interaction_network",
)


def _participants(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The two molecules of each interaction entry."""
    found = []
    for entry in entries:
        # One description per molecule; a molecule with itself has one or two.
        texts = entry.get("interactor_descriptions") or []
        # EBI-3895849-EBI-355371: the ids of the first and the second molecule.
        ids = re.findall(r"EBI-\d+", str(entry.get("id")))
        for side, text, own_id in (
            ("a", texts[:1], ids[:1]),
            ("b", texts[-1:], ids[1:]),
        ):
            if entry.get(f"accession_{side}"):
                found.append(
                    {
                        "accession": entry[f"accession_{side}"],
                        "intact_id": own_id[0] if own_id else None,
                        "name": entry.get(f"molecule_{side}"),
                        "description": text[0] if text else None,
                        "species": entry.get(f"species_{side}"),
                        "taxid": entry.get(f"species_id_{side}"),
                    }
                )
    return found


_UNIPROT = re.compile(
    r"([OPQ]\d[A-Z0-9]{3}\d|[A-NR-Z]\d(?:[A-Z][A-Z0-9]{2}\d){1,2})(-.+)?"
)
_ENSEMBL = re.compile(r"ENS[A-Z]*[GTP]\d+(\.\d+)?")


def _same_protein(participants: List[Dict[str, Any]]) -> Dict[str, str]:
    """accession -> the UniProt accession of the protein it is a form of.

    Under one gene name and species IntAct files a protein (P04637), its isoforms
    and chains (P04637-1), second UniProt entries for it (Q1MSW8) and its Ensembl
    transcripts. IntAct's description tells them from two proteins of one gene:
    CDKN2A is "Cyclin-dependent kinase inhibitor 2A" (P42771) and "Tumor
    suppressor ARF" (Q8N726).
    """
    genes: Dict[tuple, List[Dict[str, Any]]] = {}
    for p in participants:
        genes.setdefault((p["name"], p["species"]), []).append(p)
    protein_of = {}
    for forms in genes.values():
        entry = {p["accession"]: _UNIPROT.fullmatch(p["accession"]) for p in forms}
        used = Counter(m[1] for m in (entry[p["accession"]] for p in forms) if m)
        described: Dict[str, set] = {}
        for p in forms:
            match = entry[p["accession"]]
            chain = match and "-PRO" in (match[2] or "")
            # A withdrawn entry is described as "null".
            if match and not chain and p["description"] not in (None, "null"):
                described.setdefault(p["description"], set()).add(match[1])
        # Of the entries for one protein, the one most interactions are filed under.
        main = {
            accession: max(sorted(entries), key=used.__getitem__)
            for entries in described.values()
            for accession in entries
        }
        only = next(iter(main.values())) if len(set(main.values())) == 1 else None
        for accession, match in entry.items():
            if match:
                protein_of[accession] = main.get(match[1], only or match[1])
            elif only and _ENSEMBL.fullmatch(accession):
                protein_of[accession] = only
    return protein_of


def _of_species(taxid: Any) -> str:
    """The EBI Search query for interactions with a participant of a species.

    IntAct files yeast under its strain, 559292: 4932 finds 544 of 111,000.
    """
    return " OR ".join(
        f"species_id_{side}:{one}" for one in with_strains(taxid) for side in "ab"
    )


def _how_to_choose(found: List[Dict[str, Any]]) -> str:
    """What to pass when several interactors share the name."""
    count = Counter(p["taxid"] for p in found)
    settled = [
        f"{p['taxid']} for {p['species']}"
        for p in found
        if p["taxid"] and count[p["taxid"]] == 1
    ]
    if len(count) > 1 and settled:
        return (
            f"Pass species to settle it ({', '.join(settled)}), or the accession of "
            "the one you mean."
        )
    return "Pass the accession of the one you mean."


def _interactor_named(
    identifier: str, entries: List[Dict[str, Any]], species: Any = None
) -> Tuple[Dict[str, Any], List[str]]:
    """The interactor asked for, and the accessions of its other forms.

    Every search hit is an interaction and may only mention the text. Raises
    ``NotOneRecord`` when different interactors share the name.
    """
    participants = _participants(entries)
    if species:
        taxids = with_strains(species)
        participants = [p for p in participants if p["taxid"] in taxids]
    asked = identifier.strip().casefold()
    for p in participants:
        if asked in (p["accession"].casefold(), str(p["intact_id"]).casefold()):
            return p, []
    protein_of = _same_protein(participants)

    def protein(p):
        return protein_of.get(p["accession"], p["accession"])

    # The protein itself stands for its forms.
    participants.sort(key=lambda p: protein(p) != p["accession"])
    interactor, _ = the_one_named(
        identifier,
        participants,
        (
            # TP53 is human, Tp53 mouse.
            lambda p: [identifier] if p["name"] == identifier.strip() else [],
            lambda p: [p["name"]],
            lambda p: [p["description"]],
        ),
        id_of=protein,
        describe=lambda p: f"{p['name']} ({p['accession']}, {p['species']})",
        what="IntAct interactors" + (f" of species {species}" if species else ""),
        pass_instead=_how_to_choose,
    )
    others = {p["accession"] for p in participants if protein(p) == protein(interactor)}
    return interactor, sorted(others - {interactor["accession"]})


@register_tool("IntActRESTTool")
class IntActRESTTool(BaseTool):
    """
    IntAct REST API tool.
    Generic wrapper for IntAct API endpoints defined in intact_tools.json.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.base_url = "https://www.ebi.ac.uk/intact/ws"
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "application/json", "User-Agent": "ToolUniverse/1.0"}
        )
        self.timeout = 30

    def _build_url(self, args: Dict[str, Any]) -> str:
        """Build URL from endpoint template and arguments"""
        endpoint_template = self.tool_config["fields"].get("endpoint", "")
        tool_name = self.tool_config.get("name", "")

        if endpoint_template:
            url = endpoint_template
            # Replace placeholders in URL
            for k, v in args.items():
                url = url.replace(f"{{{k}}}", str(v))
            return url

        # Build URL based on tool name
        if tool_name == "intact_get_interactor":
            identifier = args.get("identifier", "")
            if identifier:
                return f"{self.base_url}/interactor/findInteractor/{identifier}"

        elif tool_name == "intact_get_interactions":
            identifier = args.get("identifier", "")
            if identifier:
                return f"{self.base_url}/interaction/findInteractions"

        elif tool_name == "intact_search_interactions":
            return f"{self.base_url}/interaction/find"

        elif tool_name == "intact_get_interaction_details":
            interaction_id = args.get("interaction_id", "")
            if interaction_id:
                return f"{self.base_url}/interaction/{interaction_id}"

        elif tool_name == "intact_get_interaction_network":
            identifier = args.get("identifier", "")
            if identifier:
                return f"{self.base_url}/interaction/findInteractions/{identifier}"

        return self.base_url

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build query parameters for IntAct API"""
        params = {}
        tool_name = self.tool_config.get("name", "")

        # For search operations
        if tool_name == "intact_search_interactions":
            if "query" in args:
                params["query"] = args["query"]
            else:
                params["query"] = "*"
            params["format"] = args.get("format", "json")

        # For interaction retrieval by identifier
        elif tool_name == "intact_get_interactions":
            identifier = args.get("identifier", "")
            if identifier:
                params["query"] = identifier
            params["format"] = args.get("format", "json")

        # For interactor retrieval (paginated)
        elif tool_name == "intact_get_interactor":
            params["page"] = args.get("page", 0)
            params["pageSize"] = args.get("pageSize", 10)

        # For interaction details
        elif tool_name == "intact_get_interaction_details":
            params["format"] = args.get("format", "json")

        # For network/interactions (paginated)
        elif tool_name == "intact_get_interaction_network":
            params["page"] = args.get("page", 0)
            params["pageSize"] = args.get("pageSize", 20)

        return params

    @staticmethod
    def _reject_unsupported_depth(arguments: Dict[str, Any]):
        """Refuse a multi-hop request this tool cannot answer.

        ``depth`` was declared (1-3, "2 for 2-hop network") and schema-validated
        but never read: every value built the same EBI Search request and
        returned the same one-hop edge list, so depth=2 and depth=3 were
        answered with the direct interactions of the queried protein and
        reported as a success. The records come from EBI Search's
        intact-interactions domain, which indexes one interaction per document
        and has no graph traversal, so there is nothing to forward the value to.
        Say so instead of silently answering a different question.
        """
        depth = arguments.get("depth")
        if depth is None or depth == 1:
            return None
        if isinstance(depth, bool) or not isinstance(depth, int) or depth < 1:
            return {
                "status": "error",
                "error": "depth must be a positive integer; only depth=1 is supported.",
            }
        return {
            "status": "error",
            "error": (
                f"intact_get_interaction_network cannot return a {depth}-hop network: "
                "it reads EBI Search's intact-interactions index, which holds one "
                "interaction per record and offers no graph traversal, so only "
                "depth=1 (the direct interactions of the queried interactor) can be "
                "answered. Call it with depth=1 and then query each partner "
                "accession in turn to expand the network one hop at a time."
            ),
        }

    @species_params(taxid=TAXID_OR_NAME, species=TAXID)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the IntAct API call"""
        # Normalize protein_id / gene_symbol / uniprot_id / protein_name → identifier
        if "identifier" not in arguments:
            for alias in (
                "uniprot_id",
                "protein_id",
                "gene_symbol",
                "gene",
                "gene_name",
                "protein_name",
                "protein",
            ):
                if arguments.get(alias):
                    arguments = dict(arguments, identifier=arguments[alias])
                    break

        tool_name = self.tool_config.get("name", "")

        if tool_name == "intact_get_interaction_network":
            refusal = self._reject_unsupported_depth(arguments)
            if refusal:
                return refusal

        # Use Complex Web Service for complex queries
        if tool_name == "intact_get_interactions_by_complex":
            return self._use_complex_web_service(arguments)

        elif tool_name == "intact_get_complex_details":
            return self._get_complex_details(arguments)
        # Use EBI Search API as primary method since IntAct direct API is unreliable
        # EBI Search's 'intact-interactions' domain carries the same records and,
        # unlike its 'intact' domain, answers an offset instead of a 500.
        if tool_name in [
            "intact_get_interactions",
            "intact_search_interactions",
            "intact_get_interactions_by_organism",
        ] or arguments.get("species"):
            return self._use_ebi_search(arguments, tool_name)

        try:
            # Build URL
            url = self._build_url(arguments)

            # Build parameters
            params = self._build_params(arguments)

            # Make API request
            response = self.session.get(url, params=params, timeout=self.timeout)

            # Check if response is HTML (API endpoint not available)
            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type:
                # Fallback to EBI Search
                return self._use_ebi_search(arguments, tool_name)

            response.raise_for_status()

            # Parse JSON response
            data = response.json()

            # Handle paginated responses from findInteractor/findInteractions
            if isinstance(data, dict) and "content" in data:
                content = data["content"]
                total = data.get("totalElements", len(content))
                meta: Dict[str, Any] = {
                    "url": response.url,
                    "count": len(content),
                    "totalElements": total,
                }
                if total > len(content):
                    meta["note"] = (
                        f"Showing {len(content)} of {total} results. "
                        "Use page/pageSize params for more."
                    )
                return {"status": "success", "data": content, "metadata": meta}

            # Build response
            meta = {"url": response.url}
            if isinstance(data, list):
                meta["count"] = len(data)
            elif isinstance(data, dict) and isinstance(data.get("data"), list):
                meta["count"] = len(data["data"])
            return {"status": "success", "data": data, "metadata": meta}

        except requests.exceptions.RequestException:
            # Fallback to EBI Search if direct API fails
            return self._use_ebi_search(arguments, tool_name)
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "url": url if "url" in locals() else None,
            }

    @staticmethod
    def _note(*parts: Optional[str]) -> str:
        """Join the notes that apply, dropping the ones that do not."""
        return " ".join(part for part in parts if part)

    def _fetch_page(
        self,
        url: str,
        params: Dict[str, Any],
        start: int,
        size: int,
    ) -> Tuple[Any, Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Fetch one page, working around EBI Search's broken offset and its size limit.

        Returns (response_or_error, data, entries, note). `data` is None when
        the first element is an error dict to return to the caller.
        """
        note = None
        if size > _EBI_SEARCH_MAX_SIZE:
            note = (
                f"size was cut to {_EBI_SEARCH_MAX_SIZE}: EBI Search refuses a "
                f"larger page (size={size} is an HTTP 500). Continue from "
                "next_start for the rest."
            )
            size = _EBI_SEARCH_MAX_SIZE
        params["size"] = size

        local_offset = 0
        if start > 0:
            if start >= _EBI_SEARCH_MAX_SIZE:
                return (
                    {
                        "status": "error",
                        "error": (
                            f"EBI Search can only return the first "
                            f"{_EBI_SEARCH_MAX_SIZE} results of a query, and "
                            f"start={start} is past that. "
                            "Narrow the query (add a species or a second "
                            "identifier) instead of paging further."
                        ),
                        "data": [],
                    },
                    None,
                    [],
                    None,
                )
            # A page that crosses the limit is served up to it.
            wanted = min(start + size, _EBI_SEARCH_MAX_SIZE)
            params["start"] = 0
            params["size"] = wanted
            local_offset = start
            note = self._note(
                note,
                f"Results {start}-{wanted} were taken from one request "
                "for the first "
                f"{wanted}: EBI Search does not serve later pages of this "
                "index reliably.",
            )
        else:
            params["start"] = start

        response = self.session.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        entries = data.get("entries", []) or []
        asked = params["size"]
        if len(entries) < min(asked, data.get("hitCount") or 0):
            # The service now and then answers with a shorter page it served
            # before (10 or 25 rows for size=100). The full list is not affected.
            again = self.session.get(
                url,
                params={**params, "start": 0, "size": _EBI_SEARCH_MAX_SIZE},
                timeout=self.timeout,
            )
            if again.status_code == 200:
                whole = again.json()
                more = whole.get("entries", []) or []
                if len(more) > len(entries):
                    response, data, entries = again, whole, more[:asked]
        if local_offset:
            entries = entries[local_offset : local_offset + size]
        return response, data, entries, note

    def _use_ebi_search(
        self, arguments: Dict[str, Any], tool_name: str
    ) -> Dict[str, Any]:
        """Use EBI Search API as fallback for IntAct queries"""
        try:
            ebi_search_url = _EBI_SEARCH_DOMAIN
            # Request the core interaction fields so entries carry the record
            # IntAct holds, not just its name. name+description alone (Feature-122A-002)
            # dropped the participants' accessions, the confidence score, the host
            # organism and the supporting PubMed IDs -- all retrievable from the
            # EBI Search IntAct domain -- so every entry, including the record
            # intact_get_interaction_details is named for, silently lost them.
            params = {
                "format": "json",
                "fields": (
                    "name,description,molecule_a,molecule_b,"
                    "accession_a,accession_b,gene_name,confidence_value,"
                    "species_label_a,species_label_b,species_id_a,species_id_b,"
                    "PUBMED,intact_link"
                ),
            }

            # Map tool names to their query parameter key and default size
            tool_query_config = {
                "intact_get_interactions": ("identifier", 25),
                "intact_get_interactor": ("identifier", 10),
                "intact_get_interactions_by_publication": ("pubmed_id", 25),
                "intact_get_interactions_by_experiment": ("experiment_id", 25),
                "intact_get_interaction_network": ("identifier", 50),
                "intact_get_interactions_by_organism": ("taxid", 25),
                # Feature-4C-3: this tool was missing here entirely, so it fell
                # back from the (permanently 404ing) direct IntAct endpoint to
                # this EBI Search fallback with no "query" param ever set --
                # every call silently returned an empty result, including the
                # tool's own documented example.
                "intact_get_interaction_details": ("interaction_id", 5),
            }

            if tool_name == "intact_search_interactions":
                params["query"] = arguments.get("query", "*")
                params["size"] = arguments.get("max", 25)
            elif tool_name in tool_query_config:
                query_key, default_size = tool_query_config[tool_name]
                query_value = arguments.get(query_key, "")
                if query_value:
                    params["query"] = query_value
                    params["size"] = (
                        arguments.get("size") or arguments.get("limit") or default_size
                    )
            species_note = id_note = None
            if tool_name in _BY_INTERACTOR and re.fullmatch(
                r"EBI-\d+", str(params.get("query")).strip(), re.IGNORECASE
            ):
                # The text search does not know these ids: EBI-1177242 finds nothing.
                params["query"] = f"id:{params['query'].strip().upper()}-EBI*"
                id_note = (
                    "By IntAct id, EBI Search finds only the interactions that list "
                    "it as the first participant; its UniProt accession finds all."
                )
            if tool_name == "intact_get_interactions_by_organism":
                if str(arguments.get("taxid")).isdigit():
                    params["query"] = _of_species(arguments["taxid"])
            elif (
                tool_name in _BY_INTERACTOR
                and arguments.get("species")
                and params.get("query")
            ):
                only = _of_species(arguments["species"])
                params["query"] = f"({params['query']}) AND ({only})"
                species_note = (
                    "Only interactions with a participant of species "
                    f"{arguments['species']} were searched."
                )
            start = max(0, int(arguments.get("first", arguments.get("start", 0))))
            size = int(params.get("size", 25) or 25)
            one_interactor = tool_name == "intact_get_interactor"
            response, data, raw_entries, size_note = self._fetch_page(
                ebi_search_url,
                params,
                start,
                max(size, _READ_FOR_A_NAME) if one_interactor else size,
            )
            if data is None:
                return response  # an error dict built by _fetch_page

            # Flatten fields into each entry for easier consumption (Feature-122A-002)
            entries = []
            for entry in raw_entries:
                flat: Dict[str, Any] = {
                    "id": entry.get("id", ""),
                    "source": entry.get("source", ""),
                }
                fields = entry.get("fields", {})
                names = fields.get("name", [])
                descs = fields.get("description", [])
                if names:
                    flat["interaction_name"] = names[0]
                if descs:
                    flat["interactor_descriptions"] = descs

                # Surface the core fields of the interaction record itself.
                # EBI Search returns each as a (possibly empty) list; take the
                # first for the single-valued ones and keep the lists as-is.
                def _first(key):
                    values = fields.get(key) or []
                    return values[0] if values else None

                mol_a, mol_b = _first("molecule_a"), _first("molecule_b")
                acc_a, acc_b = _first("accession_a"), _first("accession_b")
                if mol_a is not None:
                    flat["molecule_a"] = mol_a
                if mol_b is not None:
                    flat["molecule_b"] = mol_b
                if acc_a is not None:
                    flat["accession_a"] = acc_a
                if acc_b is not None:
                    flat["accession_b"] = acc_b
                species_a = _first("species_label_a")
                species_b = _first("species_label_b")
                if species_a is not None:
                    flat["species_a"] = species_a
                if species_b is not None:
                    flat["species_b"] = species_b
                for side in ("a", "b"):
                    taxid = _first(f"species_id_{side}")
                    if taxid is not None:
                        flat[f"species_id_{side}"] = str(taxid)
                gene_names = fields.get("gene_name") or []
                if gene_names:
                    flat["gene_names"] = gene_names
                confidence = _first("confidence_value")
                if confidence is not None:
                    flat["confidence_value"] = confidence
                pubmed_ids = fields.get("PUBMED") or []
                if pubmed_ids:
                    flat["pubmed_ids"] = pubmed_ids
                intact_link = _first("intact_link")
                if intact_link is not None:
                    flat["intact_link"] = intact_link
                entries.append(flat)

            read, entries = entries, entries[:size] if one_interactor else entries
            # Extract interaction IDs for easy access
            interaction_ids = [e["id"] for e in entries if e.get("id")]
            hit_count = data.get("hitCount")
            if hit_count is None:
                hit_count = start + len(entries)
            short_page_note = None
            if len(entries) < size and start + len(entries) < hit_count:
                # EBI Search sometimes answers with fewer entries than asked for
                # while more hits remain. Saying so keeps the caller from
                # reading a short page as the end of the list.
                short_page_note = (
                    f"EBI Search returned {len(entries)} of the {size} entries "
                    f"requested although {hit_count} hits exist; retry or "
                    "continue from next_start to get the rest."
                )

            # For interactor lookup, try to get more details if possible
            if tool_name == "intact_get_interactor" and entries:
                try:
                    species = arguments.get("species")
                    if not species:
                        # Several species in the page asked for: the caller decides.
                        interactor, other_forms = _interactor_named(
                            arguments["identifier"], entries
                        )
                        species = interactor["taxid"]
                    if species:
                        interactor, other_forms = _interactor_named(
                            arguments["identifier"], read, species
                        )
                except NotOneRecord as error:
                    return {"status": "error", "error": str(error)}
                return {
                    "status": "success",
                    "data": next(
                        e
                        for e in read
                        if interactor["accession"]
                        in (e.get("accession_a"), e.get("accession_b"))
                    ),
                    "metadata": {
                        "url": response.url,
                        "count": len(entries),
                        "hitCount": hit_count,
                        "interactor": interactor,
                        # The same protein under other accessions, and its transcripts.
                        "other_forms": other_forms,
                        "interaction_ids": interaction_ids,
                        "start": start,
                        "has_more": start + len(entries) < hit_count,
                        "next_start": (
                            start + len(entries)
                            if start + len(entries) < hit_count
                            else None
                        ),
                        "note": self._note(
                            "Data retrieved via EBI Search API (intact-interactions domain). "
                            "For detailed interactor info, use IntAct website.",
                            id_note,
                            species_note,
                            size_note,
                            short_page_note,
                        ),
                    },
                }

            # For a single interaction_id lookup, return the matching record
            # directly rather than a one-item list (Feature-4C-3).
            if tool_name == "intact_get_interaction_details":
                return {
                    "status": "success",
                    "data": entries[0] if entries else {},
                    "metadata": {
                        "url": response.url,
                        "count": len(entries),
                        "hitCount": hit_count,
                        "note": self._note(
                            "Data retrieved via EBI Search API (intact-interactions domain).",
                            size_note,
                        ),
                    },
                }

            note = "Data retrieved via EBI Search API (intact-interactions domain). Use interaction_ids to get details with intact_get_interaction_details or intact_get_interaction_network."
            if tool_name == "intact_get_interaction_network":
                note += (
                    " These are the direct (one-hop) interactions of the queried "
                    "interactor only; build a wider network by querying each partner "
                    "in turn."
                )
            if tool_name == "intact_get_interactions_by_organism":
                note = "Interactions retrieved via EBI Search API (intact-interactions domain) filtered by organism taxonomy ID. Use interaction_ids to get detailed interaction information."

            return {
                "status": "success",
                "data": entries,
                "metadata": {
                    "url": response.url,
                    "count": len(entries),
                    "hitCount": hit_count,
                    "interaction_ids": interaction_ids,
                    "start": start,
                    "has_more": start + len(entries) < hit_count,
                    "next_start": (
                        start + len(entries)
                        if start + len(entries) < hit_count
                        else None
                    ),
                    "note": self._note(
                        note, id_note, species_note, size_note, short_page_note
                    ),
                },
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"IntAct query failed (tried EBI Search fallback): {str(e)}",
            }

    def _use_complex_web_service(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Use IntAct Complex Web Service for complex queries"""
        try:
            complex_id = arguments.get("complex_id", "")
            if not complex_id:
                return {
                    "status": "error",
                    "error": "complex_id parameter is required",
                }

            # Complex Web Service endpoint - query goes in path, not params
            from urllib.parse import quote

            complex_id_encoded = quote(complex_id, safe="")
            complex_url = (
                f"https://www.ebi.ac.uk/intact/complex-ws/search/{complex_id_encoded}"
            )
            params = {
                "format": "json",
                "first": arguments.get("first", 0),
                "number": arguments.get("size", 25),
            }

            response = self.session.get(
                complex_url, params=params, timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()

            # Extract complex information
            elements = data.get("elements", [])
            total = data.get("totalNumberOfResults", 0)

            # Extract complex ACs for reference
            complex_ac_list = []
            for element in elements:
                complex_ac = element.get("complexAC", "")
                if complex_ac:
                    complex_ac_list.append(complex_ac)

            return {
                "status": "success",
                "data": elements,
                "metadata": {
                    "url": response.url,
                    "count": len(elements),
                    "totalNumberOfResults": total,
                    "complex_ac_list": complex_ac_list,
                    "note": "Data retrieved via IntAct Complex Web Service. Use complex_ac_list to reference specific complexes.",
                },
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"IntAct Complex Web Service query failed: {str(e)}",
            }

    def _get_complex_details(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed information about a specific complex by complex AC"""
        try:
            complex_ac = arguments.get("complex_ac", "")
            if not complex_ac:
                return {
                    "status": "error",
                    "error": "complex_ac parameter is required (e.g., 'CPX-915')",
                }

            # Complex Web Service details endpoint
            complex_url = (
                f"https://www.ebi.ac.uk/intact/complex-ws/complex/{complex_ac}"
            )
            params = {
                "format": "json",
            }

            response = self.session.get(
                complex_url, params=params, timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()

            return {
                "status": "success",
                "data": data,
                "metadata": {
                    "url": response.url,
                    "complex_ac": data.get("complexAc", complex_ac),
                    "complex_name": data.get("name", ""),
                    "note": "Data retrieved via IntAct Complex Web Service. Includes complex details, participants, functions, properties, and related information.",
                },
            }
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Complex '{complex_ac}' not found. Verify the complex AC is correct (e.g., 'CPX-915'). Use intact_get_interactions_by_complex to search for complexes.",
                }
            return {
                "status": "error",
                "error": f"IntAct Complex Web Service query failed: {str(e)}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"IntAct Complex Web Service query failed: {str(e)}",
            }
