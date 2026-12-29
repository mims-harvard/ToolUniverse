# interpro_member_db_tool.py
"""
InterPro member-database browse tool for ToolUniverse.

The existing InterPro tools (InterProRESTTool / InterProEntryTool /
InterProDomainArchTool) only browse INTEGRATED InterPro source entries
(IPRxxxxxx accessions) and protein->domain mappings. They cannot look up a
member-database SIGNATURE directly, browse a member database's catalog, or
enumerate the experimentally-solved PDB structures that contain a domain.

This tool fills those gaps using the InterPro REST API:

  * get_member_entry  -> GET /entry/{db}/{accession}
      Detail for a single member-database signature
      (Pfam PF00069, SMART SM00002, PANTHER PTHR10000, CDD cd00001,
       NCBIfam NF000004, SUPERFAMILY/ssf SSF52540, CATH-Gene3D, PRINTS,
       HAMAP, PIRSF, PROSITE profiles, SFLD, AntiFam), including which
       integrated InterPro entry it maps to.

  * list_member_entries -> GET /entry/{db}/
      Browse / paginate the signatures within one member database.

  * get_structures_for_entry -> GET /structure/pdb/entry/interpro/{id}
      List PDB structures whose chains contain a given InterPro domain,
      with experiment type and resolution.

  * list_member_databases -> GET /entry/
      The member-database catalog with entry counts (integrated /
      unintegrated totals per database).

API: https://www.ebi.ac.uk/interpro/api/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any
from urllib.parse import parse_qs, urlparse
from .base_tool import BaseTool
from .interpro_api import not_found_message
from .tool_registry import register_tool


INTERPRO_BASE_URL = "https://www.ebi.ac.uk/interpro/api"


def _structure_entry_locations(entry: dict, key: str) -> list:
    """Where a domain sits in a structure, in one of InterPro's two frames.

    `entry_protein_locations` is in UniProt numbering and
    `entry_structure_locations` in the structure's, with `auth_start` /
    `auth_end` carrying the PDB author numbering a paper or mutation name
    actually uses. This is the same shape the sibling
    InterProDomainArchTool.get_structures_for_domain already returns, so a
    caller joining a domain's structures to a structure's domains reads both.
    """
    out = []
    for location in entry.get(key) or []:
        if not isinstance(location, dict):
            continue
        out.append(
            {
                "fragments": [
                    {
                        "start": fragment.get("start"),
                        "end": fragment.get("end"),
                        "auth_start": fragment.get("auth_start"),
                        "auth_end": fragment.get("auth_end"),
                        "status": fragment.get("dc-status"),
                    }
                    for fragment in (location.get("fragments") or [])
                    if isinstance(fragment, dict)
                ],
                "model": location.get("model"),
                "score": location.get("score"),
                "representative": location.get("representative"),
            }
        )
    return out


# Member databases recognised by the InterPro REST API (the slug used in URLs).
VALID_MEMBER_DBS = {
    "pfam",
    "smart",
    "panther",
    "cdd",
    "ncbifam",
    "ssf",  # SUPERFAMILY
    "cathgene3d",
    "prints",
    "hamap",
    "pirsf",
    "profile",  # PROSITE profiles
    "prosite",  # PROSITE patterns
    "sfld",
    "antifam",
}


@register_tool("InterProMemberDBTool")
class InterProMemberDBTool(BaseTool):
    """
    Browse InterPro member-database signatures, the member-database catalog,
    and the PDB structures that contain an InterPro domain.

    Complements existing InterPro tools (which only handle integrated
    IPRxxxxxx entries) by exposing the member-database (signature) layer
    and structure cross-references. No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "get_member_entry")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch to the configured endpoint handler."""
        try:
            if self.endpoint == "get_member_entry":
                return self._get_member_entry(arguments)
            if self.endpoint == "list_member_entries":
                return self._list_member_entries(arguments)
            if self.endpoint == "get_structures_for_entry":
                return self._get_structures_for_entry(arguments)
            if self.endpoint == "list_member_databases":
                return self._list_member_databases(arguments)
            return {
                "status": "error",
                "error": f"Unknown endpoint: {self.endpoint}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "InterPro API request timed out",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to InterPro API",
            }
        except requests.exceptions.RequestException as exc:
            return {
                "status": "error",
                "error": f"InterPro API request failed: {exc}",
            }
        except (ValueError, KeyError, TypeError) as exc:
            return {
                "status": "error",
                "error": f"Failed to parse InterPro API response: {exc}",
            }

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_db(db: Any) -> str:
        """Map common aliases to the InterPro REST member-database slug."""
        if not isinstance(db, str):
            return ""
        d = db.strip().lower()
        aliases = {
            "superfamily": "ssf",
            "supfam": "ssf",
            "scop": "ssf",
            "gene3d": "cathgene3d",
            "cath": "cathgene3d",
            "cath-gene3d": "cathgene3d",
            "tigrfam": "ncbifam",
            "tigrfams": "ncbifam",
            "ncbifams": "ncbifam",
            "prosite_patterns": "prosite",
            "prosite_profiles": "profile",
            "prosite-profiles": "profile",
        }
        return aliases.get(d, d)

    @staticmethod
    def _entry_name(name_field: Any) -> Any:
        """InterPro entry 'name' may be a string or a {name, short} dict."""
        if isinstance(name_field, dict):
            return name_field.get("name")
        return name_field

    @staticmethod
    def _clamp_page_size(value: Any, default: int = 20) -> int:
        """Clamp a requested page_size into the InterPro-allowed 1..100 range."""
        try:
            return max(1, min(int(value), 100))
        except (ValueError, TypeError):
            return default

    def _resolve_member_db(self, arguments: Dict[str, Any]):
        """Normalize + validate member_database. Returns (db, error_dict)."""
        db = self._normalize_db(arguments.get("member_database", ""))
        if not db:
            return None, {"status": "error", "error": "member_database is required"}
        if db not in VALID_MEMBER_DBS:
            return None, {
                "status": "error",
                "error": f"Unsupported member_database '{db}'. "
                f"Valid: {', '.join(sorted(VALID_MEMBER_DBS))}",
            }
        return db, None

    def _get(self, url: str, params: Dict[str, Any] = None, empty_ok: bool = False):
        """GET with shared timeout; returns (json, error_dict). One of them is None.

        The InterPro REST API returns HTTP 204 No Content when a *list*
        query is well-formed but matches zero records (e.g. filtering
        AntiFam, which is all-family, down to entry_type=domain). For
        list-shaped endpoints (empty_ok=True) that is a legitimate empty
        result, not a failure, so we synthesize an empty payload
        ({"count": 0, "results": []}) instead of erroring. Detail-shaped
        endpoints (empty_ok=False) keep failing loudly on 204, since a 204
        there would otherwise turn into an object of all-None fields.
        """
        resp = requests.get(url, params=params or {}, timeout=self.timeout)
        if resp.status_code == 404:
            return None, {
                "status": "error",
                "error": not_found_message(resp.url, ""),
                "retriable": True,
            }
        if resp.status_code == 204:
            if empty_ok:
                return {"count": 0, "results": [], "_empty_204": True}, None
            return None, {
                "status": "error",
                "error": "InterPro API returned no content (HTTP 204) for this "
                "request: the query was valid but matched zero records.",
            }
        if resp.status_code != 200:
            return None, {
                "status": "error",
                "error": f"InterPro API HTTP error: {resp.status_code}",
            }
        return resp.json(), None

    @staticmethod
    def _next_cursor(payload: Dict[str, Any]):
        next_url = payload.get("next")
        if not next_url:
            return None
        values = parse_qs(urlparse(next_url).query).get("cursor", [])
        return values[0] if values else None

    @staticmethod
    def _add_cursor(params: Dict[str, Any], arguments: Dict[str, Any]) -> None:
        cursor = arguments.get("cursor")
        if cursor:
            params["cursor"] = cursor

    # ------------------------------------------------------------------ #
    # Endpoint: get_member_entry
    # ------------------------------------------------------------------ #
    def _get_member_entry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        db, err = self._resolve_member_db(arguments)
        if err:
            return err
        accession = (arguments.get("accession") or "").strip()
        if not accession:
            return {"status": "error", "error": "accession is required"}

        url = f"{INTERPRO_BASE_URL}/entry/{db}/{accession}"
        payload, err = self._get(url)
        if err:
            return err

        meta = payload.get("metadata", {})
        counters = meta.get("counters", {}) or {}
        integrated = meta.get("integrated")
        go_terms = self._go_term_records(meta.get("go_terms"))
        description = self._first_description(meta.get("description"))
        go_source = "the signature itself" if go_terms else None
        description_source = "the signature itself" if description else None

        # InterPro keeps GO terms, and often the abstract, on its own
        # integrated entries rather than on the member-database signature.
        # Measured live: PF00069, SM00220, cd00001, PR00386 and SSF49417 all
        # report `go_terms: null`, while the InterPro entries they are
        # integrated into carry them (IPR000719 has 2). Pfam_get_family_detail
        # already follows that hop; this tool did not, so a tool whose own
        # description promises "description, GO terms" answered `go_terms: []`
        # and `description: null` for signatures that have both.
        if integrated and (not go_terms or not description):
            parent, parent_err = self._get(
                f"{INTERPRO_BASE_URL}/entry/interpro/{integrated}"
            )
            parent_meta = (parent or {}).get("metadata") or {}
            if parent_err or not parent_meta:
                unread = (
                    f"not read: InterPro entry {integrated}, which carries them, "
                    "did not answer. This does not mean there are none; try again."
                )
                if not go_terms:
                    go_terms, go_source = None, unread
                if not description:
                    description_source = unread
            else:
                if not go_terms:
                    go_terms = self._go_term_records(parent_meta.get("go_terms"))
                    go_source = (
                        f"InterPro entry {integrated}, which this signature is "
                        "integrated into"
                    )
                if not description:
                    description = self._first_description(
                        parent_meta.get("description")
                    )
                    description_source = (
                        f"InterPro entry {integrated}, which this signature is "
                        "integrated into"
                    )
        elif not integrated:
            unintegrated = (
                "none: InterPro records GO terms on its own entries, and this "
                "signature is not integrated into one"
            )
            if not go_terms:
                go_source = unintegrated
            if not description:
                description_source = unintegrated

        result = {
            "accession": meta.get("accession"),
            "name": self._entry_name(meta.get("name")),
            "source_database": meta.get("source_database"),
            "type": meta.get("type"),
            "integrated_interpro": integrated,
            "description": description,
            "description_source": description_source,
            "go_terms": go_terms if go_terms is not None else [],
            "go_terms_source": go_source,
            "counters": {
                "proteins": counters.get("proteins"),
                "structures": counters.get("structures"),
                "taxa": counters.get("taxa"),
            },
        }
        return {"status": "success", "data": result}

    @staticmethod
    def _go_term_records(go_terms: Any) -> list:
        """InterPro GO terms, flattened to identifier / name / category."""
        return [
            {
                "identifier": g.get("identifier"),
                "name": g.get("name"),
                "category": (g.get("category") or {}).get("name")
                if isinstance(g.get("category"), dict)
                else g.get("category"),
            }
            for g in (go_terms or [])
            if isinstance(g, dict)
        ]

    @staticmethod
    def _first_description(desc: Any) -> Any:
        """Normalize the 'description' field to a single string.

        InterPro returns this in several shapes depending on the member
        database: a plain string, a list of HTML strings, or a dict with a
        'text' key (e.g. {"text": "<p>...</p>", "llm": false, ...}).
        """
        if isinstance(desc, list):
            desc = desc[0] if desc else None
        if isinstance(desc, dict):
            return desc.get("text")
        return desc

    # ------------------------------------------------------------------ #
    # Endpoint: list_member_entries
    # ------------------------------------------------------------------ #
    def _list_member_entries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        db, err = self._resolve_member_db(arguments)
        if err:
            return err

        page_size = self._clamp_page_size(arguments.get("page_size", 20))

        params = {"page_size": page_size}
        self._add_cursor(params, arguments)
        entry_type = arguments.get("entry_type")
        if entry_type:
            params["type"] = str(entry_type).strip().lower()

        url = f"{INTERPRO_BASE_URL}/entry/{db}/"
        payload, err = self._get(url, params, empty_ok=True)
        if err:
            return err

        entries = []
        for item in payload.get("results", []):
            meta = item.get("metadata", {})
            entries.append(
                {
                    "accession": meta.get("accession"),
                    "name": self._entry_name(meta.get("name")),
                    "type": meta.get("type"),
                    "integrated_interpro": meta.get("integrated"),
                }
            )
        result = {
            "member_database": db,
            "total_count": payload.get("count"),
            "returned": len(entries),
            "has_more": self._next_cursor(payload) is not None,
            "next_cursor": self._next_cursor(payload),
            "entries": entries,
        }
        if payload.get("_empty_204"):
            note = (
                "InterPro returned no content (HTTP 204) for this query: the "
                "request was valid and matched zero signatures."
            )
            if entry_type:
                note += f" The filter entry_type='{params['type']}' narrowed the results to zero."
            result["note"] = note
        return {"status": "success", "data": result}

    # ------------------------------------------------------------------ #
    # Endpoint: get_structures_for_entry
    # ------------------------------------------------------------------ #
    def _get_structures_for_entry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        interpro_id = (arguments.get("interpro_id") or "").strip().upper()
        if not interpro_id:
            return {"status": "error", "error": "interpro_id is required"}
        if not interpro_id.startswith("IPR"):
            return {
                "status": "error",
                "error": "interpro_id must be an InterPro accession like IPR000719",
            }

        page_size = self._clamp_page_size(arguments.get("page_size", 20))

        url = f"{INTERPRO_BASE_URL}/structure/pdb/entry/interpro/{interpro_id}/"
        params = {"page_size": page_size}
        self._add_cursor(params, arguments)
        payload, err = self._get(url, params, empty_ok=True)
        if err:
            return err

        structures = []
        for item in payload.get("results", []):
            meta = item.get("metadata", {})
            # Each hit's `entries` block says WHERE in the structure the domain
            # is -- which chain, which residues in both the UniProt and the PDB
            # author frames, which UniProt protein the chain maps to -- and the
            # entry's type. The row answered which structures contain the domain
            # and nothing about the containment, although the tool is named for
            # the chains that contain it. The sibling
            # get_structures_for_domain already returns this block.
            entry_rows = [e for e in (item.get("entries") or []) if isinstance(e, dict)]
            matched = next(
                (
                    e
                    for e in entry_rows
                    if str(e.get("accession") or "").upper() == interpro_id
                ),
                entry_rows[0] if entry_rows else {},
            )
            structures.append(
                {
                    "pdb_id": meta.get("accession"),
                    "title": meta.get("name"),
                    "experiment_type": meta.get("experiment_type"),
                    "resolution": meta.get("resolution"),
                    "chains": sorted(
                        {e.get("chain") for e in entry_rows if e.get("chain")}
                    ),
                    "entry_type": matched.get("entry_type"),
                    "protein": matched.get("protein"),
                    "protein_length": matched.get("protein_length"),
                    "protein_locations": _structure_entry_locations(
                        matched, "entry_protein_locations"
                    ),
                    "structure_locations": _structure_entry_locations(
                        matched, "entry_structure_locations"
                    ),
                    "entries_matched": sorted(
                        {e.get("accession") for e in entry_rows if e.get("accession")}
                    ),
                }
            )
        result = {
            "interpro_id": interpro_id,
            "total_structures": payload.get("count"),
            "returned": len(structures),
            "has_more": self._next_cursor(payload) is not None,
            "next_cursor": self._next_cursor(payload),
            "structures": structures,
        }
        if payload.get("_empty_204"):
            result["note"] = (
                "InterPro returned no content (HTTP 204) for this query: the "
                "request was valid and matched zero PDB structures for "
                f"{interpro_id}."
            )
        return {"status": "success", "data": result}

    # ------------------------------------------------------------------ #
    # Endpoint: list_member_databases
    # ------------------------------------------------------------------ #
    def _list_member_databases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{INTERPRO_BASE_URL}/entry/"
        payload, err = self._get(url)
        if err:
            return err

        entries = payload.get("entries", {})
        member_dbs = entries.get("member_databases", {}) or {}
        databases = [
            {"member_database": db, "entry_count": count}
            for db, count in member_dbs.items()
        ]
        result = {
            "databases": databases,
            "integrated_total": entries.get("integrated"),
            "unintegrated_total": entries.get("unintegrated"),
            "interpro_total": entries.get("interpro"),
            "all_total": entries.get("all"),
        }
        return {"status": "success", "data": result}
