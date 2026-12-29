"""
ZINC22 / CartBlanche Tool - Commercially Available Compounds for Virtual Screening

Provides access to the ZINC22 database via the CartBlanche22 REST API for
retrieving and structure-searching commercially available small molecules used
in virtual screening, drug discovery, and chemical biology.

ZINC22 contains billions of make-on-demand and in-stock purchasable compounds
with SMILES, computed properties (MW, LogP, heavy atoms, rings, InChI/InChIKey),
and vendor/catalog (purchasability + price) information.

API base: https://cartblanche22.docking.org, plus https://sw.docking.org
(SmallWorld, NextMove Software hosted by UCSF) for the structure search, which
CartBlanche's own endpoint answers with an empty hit list for every SMILES.
No authentication required. (Replaces the retired zinc15.docking.org service,
which now serves a bot-verification HTML wall for every endpoint.)

Reference: Tingle et al., ZINC-22, J. Chem. Inf. Model. 2023.
"""

import json
import re
import time
import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool


ZINC_BASE_URL = "https://cartblanche22.docking.org"
SMALLWORLD_BASE_URL = "https://sw.docking.org"

# SmallWorld hosts ZINC beside vendor catalogues (Enamine, Mcule, WuXi,
# ChemSpace); only the ZINC sets answer with ZINC ids, so only those are
# offered here. Each is resolved through /search/maps by the start of its
# display name, because the map files are renamed every release.
SMALLWORLD_ZINC_DATABASES = {
    "zinc20-all": ("zinc20-all", "every ZINC20 compound, purchasable or not"),
    "zinc20-forsale": ("zinc20-forsale", "ZINC20 compounds offered for sale"),
    "all-zinc": ("zinc-all", "ZINC's current all-compound set"),
    "in-stock": ("in-stock", "a vendor has it on the shelf"),
    "old-in-stock": ("old-in-stock", "the previous in-stock release"),
    "wait-ok": ("wait-ok", "in stock or make-on-demand"),
    "interesting": ("zinc-interesting", "drugs, bioactives, natural products"),
    "informer-set": ("informer-set", "deliverable within about a week"),
}
SMALLWORLD_DATABASE_ALIASES = {
    "zinc20": "zinc20-all",
    "zinc20,zinc22": "zinc20-all",
    "zinc22,zinc20": "zinc20-all",
    "zinc": "zinc20-all",
}
# The per-edit-type budgets: terminal, ring and linker atoms down and up,
# major and minor transmutation, substitution. All are set to `dist`, as the
# search page does, so `dist` alone decides how far a hit may be.
SMALLWORLD_EDIT_LIMITS = ("tdn", "tup", "rdn", "rup", "ldn", "lup", "maj", "min", "sub")
SMALLWORLD_VIEW_COLUMNS = ("alignment", "dist", "ecfp4", "daylight")
# END: the search ran to its end. MISS: nothing of this shape is in the map.
SMALLWORLD_FINAL_STATUSES = ("END", "MISS")

# CartBlanche's /substance/{id}.json is usually under a second but goes quiet
# for stretches: measured 2026-12-28 on ZINC000000000053, twelve requests one
# minute apart, ten took 0.67-0.77 s and the eleventh took 29.4 s for the same
# 93,404-byte answer, followed by 15.4 s. A 30 s budget drops that answer on
# the floor and calls it a timeout. The budget for a substance lookup is
# therefore its own, and longer; SmallWorld's structure search keeps the 30 s
# one, because SmallWorld ends a long search itself after a few seconds and a
# longer wait there buys nothing.
SUBSTANCE_TIMEOUT = 120


def _number(value: Any) -> Optional[float]:
    """A float, or None when the field is absent or not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@register_tool("ZincTool")
class ZincTool(BaseTool):
    """
    Tool for querying the ZINC22 database of commercially available compounds
    via the CartBlanche22 API.

    ZINC22 is a free database of commercially-available compounds for virtual
    screening, maintained by the Irwin and Shoichet labs at UCSF.

    Supported operations:
    - get_compound: Get details for a ZINC ID (structure + computed properties)
    - get_purchasable: Get the vendor/catalog (purchasability + price) list for a ZINC ID
    - search_by_smiles: Structure search by SMILES, on SmallWorld
    - search_compounds: NOT supported by CartBlanche22 (no free-text/name search)
    - search_by_properties: NOT supported by CartBlanche22 (no property-range search)
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "Mozilla/5.0 (compatible; ToolUniverse/1.0)"}
        )
        self.timeout = 30
        self.substance_timeout = SUBSTANCE_TIMEOUT

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the ZINC22/CartBlanche tool with given arguments."""
        operation = arguments.get("operation")
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }

        operation_handlers = {
            "get_compound": self._get_compound,
            "get_purchasable": self._get_purchasable,
            "search_by_smiles": self._search_by_smiles,
            "search_compounds": self._unsupported_name_search,
            "search_by_properties": self._unsupported_property_search,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}".format(operation),
                "available_operations": list(operation_handlers.keys()),
            }

        waited = (
            self.substance_timeout
            if operation in ("get_compound", "get_purchasable")
            else self.timeout
        )
        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    "ZINC22 (CartBlanche) did not answer within {}s. This is an "
                    "outage or a slow spell at the service, not an answer about "
                    "the compound: try again.".format(waited)
                ),
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to ZINC22 (CartBlanche) API",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": "ZINC22 operation failed: {}".format(str(e)),
            }

    # ------------------------------------------------------------------ #
    # HTTP helpers
    # ------------------------------------------------------------------ #
    def _get_json(
        self,
        url: str,
        params: Optional[Dict] = None,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        """GET a URL and return parsed JSON wrapped in an {ok, ...} envelope."""
        response = self.session.get(
            url, params=params or {}, timeout=timeout or self.timeout
        )
        if response.status_code == 404:
            return {"ok": False, "status_code": 404, "error": "Resource not found"}
        if response.status_code != 200:
            return {
                "ok": False,
                "status_code": response.status_code,
                "error": "CartBlanche API returned status {}".format(
                    response.status_code
                ),
            }
        try:
            return {"ok": True, "data": response.json()}
        except ValueError:
            return {
                "ok": False,
                "status_code": 200,
                "error": "Invalid (non-JSON) response from CartBlanche API",
                "response_snippet": response.text[:200],
            }

    @staticmethod
    def _normalize_zinc_id(zinc_id: str) -> str:
        """Normalize a ZINC ID to canonical 'ZINC' + 12-digit/code form."""
        zinc_id = str(zinc_id).strip()
        if not zinc_id.upper().startswith("ZINC"):
            zinc_id = "ZINC" + zinc_id
        # Preserve case for ZINC22 alphanumeric IDs; uppercase the 'ZINC' prefix.
        return "ZINC" + zinc_id[4:]

    def _fetch_substance(self, zinc_id: str) -> Dict[str, Any]:
        """Fetch the raw /substance/{id}.json record.

        This is the one call that needs more than the 30 s the rest of this
        tool uses: see SUBSTANCE_TIMEOUT.
        """
        url = "{}/substance/{}.json".format(ZINC_BASE_URL, zinc_id)
        return self._get_json(url, timeout=self.substance_timeout)

    def _resolve_substance(self, raw_id: Any) -> Dict[str, Any]:
        """Validate a ZINC ID, fetch its substance record, and normalize errors.

        Returns ``{"ok": True, "zinc_id": ..., "substance": ...}`` on success,
        or ``{"ok": False, "error": {...}}`` carrying a ready-to-return
        ``{status: error}`` envelope shared by _get_compound / _get_purchasable.
        """
        if not raw_id:
            return {
                "ok": False,
                "error": {"status": "error", "error": "zinc_id parameter is required"},
            }

        zinc_id = self._normalize_zinc_id(raw_id)
        result = self._fetch_substance(zinc_id)
        if not result["ok"]:
            if result.get("status_code") == 404:
                message = "Compound {} not found in ZINC22".format(zinc_id)
            else:
                message = result["error"]
            return {"ok": False, "error": {"status": "error", "error": message}}

        return {"ok": True, "zinc_id": zinc_id, "substance": result["data"]}

    # ------------------------------------------------------------------ #
    # Operation handlers
    # ------------------------------------------------------------------ #
    def _get_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get structure + computed properties for a ZINC ID."""
        resolved = self._resolve_substance(arguments.get("zinc_id"))
        if not resolved["ok"]:
            return resolved["error"]

        zinc_id = resolved["zinc_id"]
        sub = resolved["substance"]
        tranche = sub.get("tranche_details") or {}
        catalogs = sub.get("catalogs") or []

        compound = {
            "zinc_id": sub.get("zinc_id", zinc_id),
            "smiles": sub.get("smiles"),
            "formula": sub.get("mol_formula"),
            "mwt": tranche.get("mwt"),
            "logp": tranche.get("logp"),
            "heavy_atoms": tranche.get("heavy_atoms"),
            "hetero_atoms": sub.get("hetero_atoms"),
            "rings": sub.get("rings"),
            "inchi": tranche.get("inchi"),
            "inchikey": tranche.get("inchikey"),
            "database": sub.get("db"),
            "n_catalogs": len(catalogs),
        }

        return {
            "status": "success",
            "data": compound,
        }

    def _get_purchasable(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return the vendor/catalog (purchasability + price) list for a ZINC ID."""
        resolved = self._resolve_substance(arguments.get("zinc_id"))
        if not resolved["ok"]:
            return resolved["error"]

        zinc_id = resolved["zinc_id"]
        sub = resolved["substance"]
        catalogs = sub.get("catalogs") or []

        vendors = []
        for cat in catalogs:
            vendors.append(
                {
                    "catalog_name": cat.get("catalog_name"),
                    "supplier_code": cat.get("supplier_code"),
                    "price": cat.get("price"),
                    "quantity": cat.get("quantity"),
                    "unit": cat.get("unit"),
                    "shipping": cat.get("shipping"),
                    "purchasable": bool(cat.get("purchase")),
                    "url": cat.get("url"),
                }
            )

        return {
            "status": "success",
            "data": {
                "zinc_id": sub.get("zinc_id", zinc_id),
                "smiles": sub.get("smiles"),
                "vendor_count": len(vendors),
                "vendors": vendors,
            },
        }

    def _search_by_smiles(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Structure-search ZINC by SMILES on SmallWorld.

        CartBlanche's own structure search answers SUCCESS with an empty hit
        list for every SMILES, including those of compounds it serves by id
        (measured 2026-12-27: benzene, aspirin, paracetamol, ibuprofen and its
        own example structure, dist 0 to 4, as a form field and as a file), so
        the search runs on SmallWorld, which CartBlanche's own pages link to:

            GET /search/submit   server-sent events, ending in END or MISS
            GET /search/view     the hit list of that search, by its `hlid`
        """
        smiles = str(arguments.get("smiles") or "").strip()
        if not smiles:
            return {"status": "error", "error": "smiles parameter is required"}

        try:
            dist = int(arguments.get("dist", 0) or 0)
            count = int(arguments.get("count", 10) or 10)
        except (TypeError, ValueError):
            return {"status": "error", "error": "dist and count must be whole numbers"}
        dist = max(0, min(dist, 12))
        count = max(1, min(count, 100))

        database = self._smallworld_database(arguments.get("database"))
        if "error" in database:
            return database

        search = self._smallworld_submit(smiles, database["map_file"], dist)
        if "error" in search:
            return search

        hits = self._smallworld_hits(search["hlid"], count)
        if "error" in hits:
            return hits

        # MISS: SmallWorld read no molecule of this shape in this database. It
        # answers the same way for a SMILES it cannot parse, so the error says
        # both rather than picking one.
        if not hits["data"]:
            if search["complete"]:
                reason = (
                    f"SmallWorld found nothing for '{smiles}' in "
                    f"{database['name']} ({database['entries']:,} compounds). It "
                    "answers the same way for a structure that is not there and "
                    "for a SMILES it cannot read, so check the SMILES, then try "
                    "a wider dist or another database."
                )
            else:
                reason = (
                    f"SmallWorld ended the search for '{smiles}' in "
                    f"{database['name']} before it had finished, and had found "
                    "nothing by then. This is not an answer about ZINC: try "
                    "dist 0, which finishes on every set, or a smaller database."
                )
            return {
                "status": "error",
                "error": reason,
                "query_smiles": smiles,
                "database": database["name"],
                # A MISS is a finished search; an empty hit list makes the view
                # report state ERROR either way, so the stream has the answer.
                "search_complete": search["complete"],
            }

        result = {
            "status": "success",
            "data": hits["data"],
            "count": len(hits["data"]),
            "query_smiles": smiles,
            "dist": dist,
            "database": database["name"],
            "database_entries": database["entries"],
            "hits_found": hits["hits_found"],
            "exact_matches": sum(1 for hit in hits["data"] if hit["match"] == "exact"),
            "search_complete": search["complete"] and hits["complete"],
            "match_basis": (
                "distance is SmallWorld's graph edit distance from the query: 0 "
                "is the same molecular graph ('exact'), more than 0 an analogue "
                "('near'). That graph carries no stereochemistry, so every "
                "stereoisomer of the query is reported as exact. At dist 0 "
                "SmallWorld also lists the query's near neighbours; their own "
                "distance is what separates them from the exact hits."
            ),
        }
        if not result["search_complete"]:
            # SmallWorld stops a long search of its own accord (after about
            # 5 s on the 1.9-billion-compound set). The hits it has are real;
            # what is unknown is what else it would have found.
            result["note"] = (
                f"SmallWorld ended this search before it finished, so these "
                f"{len(hits['data'])} hit(s) are what it had found by then and "
                "not the whole answer. A smaller database or a smaller dist "
                "finishes; dist 0 finishes even on the largest."
            )
        elif hits["hits_found"] > len(hits["data"]):
            result["note"] = (
                f"{hits['hits_found']} hits were found; the {len(hits['data'])} "
                "nearest are returned (raise `count` for more)."
            )
        return result

    def _smallworld_database(self, requested: Any) -> Dict[str, Any]:
        """Resolve a ZINC database name against SmallWorld's live map list.

        The map files carry the release (``ZINC20-All-25Q2.smi.anon``) and are
        renamed every release; an old name is refused with HTTP 400 "Could not
        find database", so the name is looked up instead of pinned.
        """
        alias = str(requested or "zinc20-all").strip().lower()
        alias = SMALLWORLD_DATABASE_ALIASES.get(alias, alias)
        if alias not in SMALLWORLD_ZINC_DATABASES:
            known = ", ".join(sorted(SMALLWORLD_ZINC_DATABASES))
            error = (
                f"'{requested}' is not one of the ZINC databases SmallWorld "
                f"searches: {known}."
            )
            if "zinc22" in alias:
                error += (
                    " ZINC-22 itself is searchable only on swp.docking.org, "
                    "which needs a login ToolUniverse does not have; "
                    "'zinc20-all' covers 1.9 billion ZINC20 compounds."
                )
            return {"status": "error", "error": error}

        prefix = SMALLWORLD_ZINC_DATABASES[alias][0]
        try:
            response = self.session.get(
                f"{SMALLWORLD_BASE_URL}/search/maps", timeout=self.timeout
            )
            maps = response.json() if response.status_code == 200 else None
        except (requests.exceptions.RequestException, ValueError):
            maps = None
        if not isinstance(maps, dict):
            return {
                "status": "error",
                "error": "SmallWorld did not list its databases at "
                f"{SMALLWORLD_BASE_URL}/search/maps, so no search was sent.",
            }

        for map_file, entry in sorted(maps.items()):
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            if not name.lower().startswith(prefix) or not entry.get("enabled", True):
                continue
            return {
                "map_file": map_file,
                "name": name,
                "entries": int(entry.get("numEntries") or 0),
            }
        return {
            "status": "error",
            "error": f"SmallWorld is not serving the '{alias}' database at the "
            f"moment; its current list is at {SMALLWORLD_BASE_URL}/search/maps.",
        }

    def _smallworld_submit(
        self, smiles: str, map_file: str, dist: int, attempt: int = 0
    ) -> Dict[str, Any]:
        """Run one search; its hit-list id, and whether it ran to its end."""
        params = {
            "smi": smiles,
            "db": map_file,
            "dist": dist,
            "scores": "Atom Alignment,ECFP4,Daylight",
            **{key: dist for key in SMALLWORLD_EDIT_LIMITS},
        }
        deadline = time.time() + self.timeout
        hlid = None
        last_status = None
        try:
            response = self.session.get(
                f"{SMALLWORLD_BASE_URL}/search/submit",
                params=params,
                stream=True,
                timeout=self.timeout,
            )
            if response.status_code != 200:
                response.close()
                return {
                    "status": "error",
                    "error": "SmallWorld refused the search, HTTP "
                    f"{response.status_code}",
                    "detail": response.text[:200],
                }
            try:
                for line in response.iter_lines(decode_unicode=True):
                    if line and line.startswith("data:"):
                        try:
                            event = json.loads(line[len("data:") :])
                        except ValueError:
                            continue
                        hlid = event.get("hlid", hlid)
                        last_status = event.get("status", last_status)
                        if last_status in SMALLWORLD_FINAL_STATUSES:
                            break
                    if time.time() > deadline:
                        break
            finally:
                response.close()
        except requests.exceptions.RequestException as e:
            # The server closes a kept-alive connection after a search, so the
            # next search on it can start with RemoteDisconnected. One retry on
            # a fresh connection, rather than reporting a failure that is only
            # this pool's.
            if attempt == 0:
                time.sleep(0.5)
                self.session.close()
                return self._smallworld_submit(smiles, map_file, dist, attempt + 1)
            return {"status": "error", "error": f"SmallWorld search failed: {e}"}

        if hlid is None:
            return {
                "status": "error",
                "error": "SmallWorld accepted the request but reported no search "
                f"(its last word was {last_status!r}).",
            }
        return {"hlid": hlid, "complete": last_status in SMALLWORLD_FINAL_STATUSES}

    def _smallworld_hits(self, hlid: Any, count: int) -> Dict[str, Any]:
        """Read a search's hit list, nearest first."""
        params = {
            "hlid": hlid,
            "start": 0,
            "length": count,
            "draw": 1,
            "order[0][column]": 0,
            "order[0][dir]": "asc",
        }
        for index, name in enumerate(SMALLWORLD_VIEW_COLUMNS):
            params[f"columns[{index}][data]"] = index
            params[f"columns[{index}][name]"] = name
        fetched = self._get_json(f"{SMALLWORLD_BASE_URL}/search/view", params)
        if not fetched["ok"]:
            return {"status": "error", "error": fetched["error"]}
        payload = fetched["data"]
        if not isinstance(payload, dict):
            return {
                "status": "error",
                "error": "SmallWorld's hit list was not in the expected form.",
            }
        state = payload.get("status")
        state = state.get("state") if isinstance(state, dict) else None
        rows = payload.get("data")
        hits = []
        for row in rows if isinstance(rows, list) else []:
            hit = self._smallworld_hit(row)
            if hit:
                hits.append(hit)
        return {
            "data": hits,
            "hits_found": int(payload.get("recordsFiltered") or len(hits)),
            # DONE is the only state that means the whole search was run;
            # ERROR is what a search stopped part-way reports, hits and all.
            "complete": state == "DONE",
        }

    @staticmethod
    def _smallworld_hit(row: Any) -> Optional[Dict[str, Any]]:
        """One ``/search/view`` row as a hit record, or None if unreadable."""
        if not isinstance(row, list) or not row or not isinstance(row[0], dict):
            return None
        alignment = row[0]
        hit_smiles = str(alignment.get("hitSmiles") or "").strip()
        if not hit_smiles:
            return None
        # "CC(=O)Oc1ccccc1C(=O)O 53": the structure and the database's own id,
        # a bare number in most sets and already ZINC-prefixed in others
        # (interesting.smi.anon), so it is never prefixed blindly: 'ZINC' +
        # 'ZINC000000000053' is a 404 at CartBlanche.
        structure, _, identifier = hit_smiles.rpartition(" ")
        structure, identifier = (structure or hit_smiles), identifier.strip()
        zinc_id = None
        if identifier.upper().startswith("ZINC"):
            zinc_id = identifier.upper()
        elif identifier.isdigit():
            zinc_id = "ZINC" + identifier.zfill(12)

        def column(index: int) -> Any:
            value = row[index] if len(row) > index else None
            return value if isinstance(value, (int, float)) else None

        distance = column(1)
        return {
            "zinc_id": zinc_id,
            "database_id": identifier or None,
            "smiles": structure,
            "distance": distance,
            "match": "exact" if distance == 0 else "near",
            "ecfp4_similarity": column(2),
            "daylight_similarity": column(3),
            "formula": re.sub(r"<[^>]+>", "", str(alignment.get("mf") or "")) or None,
            "mwt": _number(alignment.get("mw")),
        }

    def _unsupported_name_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Free-text / name search is not offered by CartBlanche22."""
        return {
            "status": "error",
            "error": "Name/free-text compound search is not supported by ZINC22 "
            "(CartBlanche22). ZINC is structure- and ID-centric. Use "
            "ZINC_search_by_smiles with a SMILES string to find compounds, "
            "or ZINC_get_compound / ZINC_get_purchasable with a known ZINC ID.",
            "supported_search": "search_by_smiles (structure search by SMILES)",
        }

    def _unsupported_property_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Molecular-property-range search is not offered by CartBlanche22."""
        return {
            "status": "error",
            "error": "Molecular-property-range search is not supported by ZINC22 "
            "(CartBlanche22). CartBlanche only offers structure search "
            "(by SMILES/SMARTS), ZINC-ID lookup, and supplier lookup. Use "
            "ZINC_search_by_smiles to find compounds by structure, then "
            "ZINC_get_compound to read each hit's MW/LogP and filter client-side.",
            "supported_search": "search_by_smiles (structure search by SMILES)",
        }
