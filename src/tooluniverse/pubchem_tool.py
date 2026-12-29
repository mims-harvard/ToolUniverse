# pubchem_tool.py

import base64
import requests
import re
from collections import Counter
from urllib.parse import quote
from .base_tool import BaseTool
from .tool_registry import register_tool

# Base URL for PubChem PUG-REST
PUBCHEM_BASE_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"

# Base URL for PubChem PUG-View
PUBCHEM_PUGVIEW_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug_view"

DEFAULT_IDS = 5000
DEFAULT_ROWS = 200
MAX_PAGE = 100000

# PubChem's /xrefs/{type} endpoint accepts only this fixed vocabulary.
# Database-specific identifiers (ChEBI, KEGG, ChEMBL, InChIKey, ...) are NOT
# xref types — they are embedded inside the 'RegistryID' values — so passing
# them yields an opaque HTTP 400 "Invalid xrefs type". We validate up front.
PUBCHEM_XREF_TYPES = frozenset(
    {
        "RegistryID",
        "RN",
        "PubMedID",
        "MMDBID",
        "ProteinGI",
        "NucleotideGI",
        "TaxonomyID",
        "MIMID",
        "GeneID",
        "ProbeID",
        "PatentID",
        "SourceName",
        "SourceCategory",
        "DBURL",
        "SBURL",
    }
)


@register_tool("PubChemRESTTool")
class PubChemRESTTool(BaseTool):
    """
    Generic PubChem PUG-REST tool class.
    Directly concatenates URL from the fields.endpoint template and sends requests to PubChem PUG-REST.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # Read endpoint template directly from fields config
        self.endpoint_template = tool_config["fields"]["endpoint"]
        # input_description and output_description might not be used, but kept for LLM reference
        self.input_description = tool_config["fields"].get("input_description", "")
        self.output_description = tool_config["fields"].get("output_description", "")
        # If property_list exists, it will be used to replace {property_list} placeholder
        self.property_list = tool_config["fields"].get("property_list", None)
        # Parameter schema (properties may include required field)
        self.param_schema = tool_config["parameter"]["properties"]
        self.use_pugview = tool_config["fields"].get("use_pugview", False)
        self.output_format = tool_config["fields"].get("return_format", None)
        # When set, run() parses the raw PC_Substances record into a flat
        # depositor-level summary and (optionally) merges linked compound CIDs,
        # rather than returning the raw PUG payload. Keyed off a fields flag so
        # this stays within the existing PubChemRESTTool type — no new class.
        # How a long answer is paged: "server" (PubChem stores the list and
        # serves pages), "lists" or "bioactivity" (cut here after download).
        self.page_mode = tool_config["fields"].get("page_mode")
        self.substance_record = tool_config["fields"].get("substance_record", False)

    def _build_url(self, arguments: dict) -> str:
        """
        Use regex to replace all {placeholder} in endpoint_template to generate complete URL path.
        For example endpoint_template="/compound/cid/{cid}/property/{property_list}/JSON"
        arguments={"cid":2244}, property_list=["MolecularWeight","IUPACName"]
        → "/compound/cid/2244/property/MolecularWeight,IUPACName/JSON"
        Finally returns "https://pubchem.ncbi.nlm.nih.gov/rest/pug" + concatenated path.
        """
        arguments = dict(arguments)
        url_path = self.endpoint_template

        # PubChem requires SMILES containing URL separators in a form-encoded
        # POST body. Even percent-encoded slashes are decoded by the routing
        # layer before the structure parser sees them.
        if self._requires_smiles_post(arguments):
            url_path = url_path.replace("/{smiles}", "")
            arguments.pop("smiles")

        # Replace {property_list}. Prefer a caller-supplied `properties`
        # argument over the fixed config default so the caller can choose
        # which properties to fetch — the tool is "get_compound_properties"
        # but previously ignored the requested set and always returned the
        # three configured defaults.
        if "{property_list}" in url_path:
            user_props = arguments.get("properties")
            if user_props:
                prop_list = (
                    user_props
                    if isinstance(user_props, list)
                    else [p.strip() for p in str(user_props).split(",") if p.strip()]
                )
            else:
                prop_list = self.property_list or []
            if prop_list:
                encoded_properties = [quote(str(prop), safe="") for prop in prop_list]
                url_path = url_path.replace(
                    "{property_list}", ",".join(encoded_properties)
                )

        # Find all placeholders {xxx} in template
        placeholders = re.findall(r"\{([^{}]+)\}", url_path)
        for ph in placeholders:
            if ph not in arguments:
                # Fix-R41A-1: a caller who omits a placeholder that has its
                # own schema "default" (e.g. image_size) is relying on the
                # documented default, not making an error -- confirmed live
                # PubChem_get_compound_2D_image_by_CID({"cid": 2244}) used
                # to raise here even though image_size's schema default
                # ("200x200") is exactly the value the tool's own docs
                # promise. Fall back to it before treating this as missing.
                default = (
                    self.tool_config.get("parameter", {})
                    .get("properties", {})
                    .get(ph, {})
                    .get("default")
                )
                if default is not None:
                    arguments = dict(arguments, **{ph: default})
                else:
                    # If a placeholder cannot find corresponding value in arguments, report error
                    raise ValueError(
                        f"Missing required parameter '{ph}' to replace placeholder in URL."
                    )
            val = arguments[ph]
            if ph == "xref_types" and isinstance(val, str):
                val = [item.strip() for item in val.split(",") if item.strip()]
            # Encode each path/query placeholder component. Valid SMILES can
            # contain '/', '#', and '?', which otherwise alter the URL route.
            if isinstance(val, (list, tuple)):
                val_str = ",".join(quote(str(item), safe="") for item in val)
            else:
                val_str = quote(str(val), safe="")
            url_path = url_path.replace(f"{{{ph}}}", val_str)

        # Handle xref_types parameter. Validate against PubChem's fixed
        # vocabulary first so an invalid type returns an actionable error
        # instead of an opaque HTTP 400 "Invalid xrefs type".
        if "xref_types" in arguments:
            requested = arguments["xref_types"]
            if isinstance(requested, str):
                requested = [t.strip() for t in requested.split(",") if t.strip()]
            invalid = [t for t in requested if t not in PUBCHEM_XREF_TYPES]
            if invalid:
                raise ValueError(
                    f"Invalid xref_types {invalid}. PubChem /xrefs accepts only: "
                    f"{', '.join(sorted(PUBCHEM_XREF_TYPES))}. Database "
                    "cross-references such as ChEBI, KEGG, ChEMBL and InChIKey "
                    "are not separate xref types — they appear inside the "
                    "'RegistryID' values, so use xref_types=['RegistryID']."
                )
            url_path = url_path.replace("{xref_list}", ",".join(requested))

        # Finally combine into complete URL
        if self.use_pugview:
            full_url = PUBCHEM_PUGVIEW_URL + url_path
        else:
            full_url = PUBCHEM_BASE_URL + url_path

        # Handle special parameters
        if "threshold" in arguments:
            # Convert 0-1 threshold to 0-100 integer
            threshold = float(arguments["threshold"])
            if 0 <= threshold <= 1:
                # round, not int: 0.58 * 100 is 57.99999999999999
                threshold = round(threshold * 100)
            # Add threshold parameter to URL
            if "?" in full_url:
                full_url += f"&Threshold={threshold}"
            else:
                full_url += f"?Threshold={threshold}"

        return full_url

    def _requires_smiles_post(self, arguments: dict) -> bool:
        """Return whether a SMILES input must move from the path to POST data."""
        smiles = arguments.get("smiles")
        return (
            "{smiles}" in self.endpoint_template
            and isinstance(smiles, str)
            and any(separator in smiles for separator in "/?#")
        )

    @staticmethod
    def _parse_substance_payload(payload: dict) -> dict:
        """Flatten one raw PC_Substances entry into a depositor-level summary.

        Returns the parsed record dict (without linked CIDs), or None when the
        payload contains no substance entry.
        """
        substances = (payload or {}).get("PC_Substances") or []
        if not substances:
            return None
        rec = substances[0]

        sid = (rec.get("sid") or {}).get("id")

        # source.db.name is the depositor's source identifier; source_id.str /
        # source_id.id is that depositor's own record id for the substance.
        db = (rec.get("source") or {}).get("db") or {}
        source_id_obj = db.get("source_id") or {}
        source_id = source_id_obj.get("str")
        if source_id is None:
            source_id = source_id_obj.get("id")

        # xref entries are heterogeneous (regid / patent / dburl / ...); surface
        # them as-is plus a flat list of registry ids for convenience.
        xrefs = rec.get("xref") or []
        registry_ids = [
            x["regid"] for x in xrefs if isinstance(x, dict) and "regid" in x
        ]

        return {
            "sid": sid,
            "source_name": db.get("name"),
            "source_id": source_id,
            "synonyms": rec.get("synonyms") or [],
            "comment": rec.get("comment") or [],
            "registry_ids": registry_ids,
            "xrefs": xrefs,
        }

    def _run_substance_record(self, arguments: dict) -> dict:
        """Fetch and parse a PubChem SUBSTANCE (SID) record, merging linked CIDs."""
        sid = arguments.get("sid")
        if sid is None or str(sid).strip() == "":
            return {"status": "error", "error": "Parameter 'sid' is required."}
        sid = str(sid).strip()
        if not sid.isdigit():
            return {
                "status": "error",
                "error": f"Invalid 'sid' {sid!r}: a PubChem SID must be a positive integer.",
            }

        base = f"{PUBCHEM_BASE_URL}/substance/sid/{sid}"

        # 1. Main substance record
        try:
            resp = requests.get(f"{base}/JSON", timeout=30)
        except requests.Timeout:
            return {
                "status": "error",
                "error": "Request to PubChem PUG-REST timed out, retry later.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to request PubChem PUG-REST: {str(e)}",
            }

        if resp.status_code == 404:
            return {
                "status": "success",
                "found": False,
                "data": {"sid": sid},
                "metadata": {
                    "note": f"No PubChem substance record found for SID {sid}."
                },
            }
        if resp.status_code != 200:
            detail = resp.text
            try:
                fault = resp.json().get("Fault")
                if fault:
                    detail = fault.get("Message", detail)
            except Exception:
                pass
            return {
                "status": "error",
                "error": f"PubChem API returned HTTP {resp.status_code}",
                "detail": detail,
            }

        try:
            payload = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": "PubChem substance response could not be parsed as JSON.",
            }

        record = self._parse_substance_payload(payload)
        if record is None:
            return {
                "status": "success",
                "found": False,
                "data": {"sid": sid},
                "metadata": {
                    "note": f"No PubChem substance record found for SID {sid}."
                },
            }

        # 2. Linked compound CIDs (best-effort — never fail the whole call on this)
        linked_cids = []
        try:
            cresp = requests.get(f"{base}/cids/JSON", timeout=30)
            if cresp.status_code == 200:
                info = cresp.json().get("InformationList", {}).get("Information") or [
                    {}
                ]
                linked_cids = info[0].get("CID") or []
        except Exception:
            linked_cids = []
        record["linked_cids"] = linked_cids

        return {
            "status": "success",
            "found": True,
            "data": record,
            "metadata": {
                "sid": int(sid),
                "source_url": f"{base}/JSON",
                "linked_cid_count": len(linked_cids),
            },
        }

    @staticmethod
    def _cid_not_found(payload):
        """Turn PubChem's CID-0 not-found sentinel into a real error.

        Fix-R4A-9: a structure PubChem does not hold is answered at HTTP 200
        with {"IdentifierList": {"CID": [0]}}. CID 0 is a sentinel, not a
        compound, so the wrapper reported status "success" and callers chained
        it forward -- PubChem_get_compound_properties_by_CID({"cid": 0}) then
        died with an opaque "Invalid ID, must be positive integer" two steps
        later. Novel or proprietary analogues are exactly the inputs that hit
        this. The name-based sibling already reports a clean HTTP 404 /
        "No CID found", so match that behaviour.
        """
        if not isinstance(payload, dict):
            return None
        cids = (payload.get("IdentifierList") or {}).get("CID")
        if isinstance(cids, list) and cids and all(c == 0 for c in cids):
            return {
                "status": "error",
                "error": "No CID found",
                "detail": (
                    "PubChem has no compound record matching this structure "
                    "(it returned the CID 0 not-found sentinel). The structure "
                    "may be novel, or the input notation may need correcting."
                ),
            }
        return None

    #: PubChem renamed two SMILES properties. A request under the legacy name
    #: is answered under the current one, so the legacy name is not "missing".
    _PROPERTY_RENAMES = {
        "CanonicalSMILES": "ConnectivitySMILES",
        "IsomericSMILES": "SMILES",
    }

    def _requested_properties(self, arguments: dict) -> list:
        """The property names this call asked PubChem for, in order."""
        user_props = arguments.get("properties")
        if user_props:
            if isinstance(user_props, (list, tuple)):
                return [str(p).strip() for p in user_props if str(p).strip()]
            return [p.strip() for p in str(user_props).split(",") if p.strip()]
        return list(self.property_list or [])

    def _compound_exists(self, cid) -> bool:
        """Whether PubChem holds a compound record for this CID.

        /property/<names>/JSON cannot answer it: measured live, a CID PubChem
        does not hold and a CID whose requested property has no value both come
        back at HTTP 200 as ``{"PropertyTable": {"Properties": [{"CID": n}]}}``.
        /description/JSON separates them -- 404 "Record not found" for CID
        999999999, HTTP 200 with the CID and its Title (133 bytes) for insulin
        aspart CID 16132418, which has no XLogP -- and is small enough to spend
        only on the rare answer that carried no value at all.
        """
        try:
            resp = requests.get(
                f"{PUBCHEM_BASE_URL}/compound/cid/{quote(str(cid), safe='')}"
                "/description/JSON",
                timeout=30,
            )
        except Exception:
            # The existence check is an explanation, not the answer. If it
            # cannot be made, say nothing about existence rather than claim it.
            return True
        return resp.status_code == 200

    def _property_values_missing(self, payload: dict, arguments: dict):
        """PubChem answered the property request with no value at all.

        /property/<names>/JSON returns HTTP 200 for a CID it does not hold, with
        a row carrying the CID and nothing else -- measured live for CID
        999999999 against MolecularWeight,IUPACName,ConnectivitySMILES and
        against MolecularFormula alone. The wrapper reported
        ``{"status": "success", "data": {"PropertyTable": {"Properties":
        [{"CID": 999999999}]}}}``: a success whose record holds no property, so
        a caller cannot tell a wrong identifier from a property PubChem has not
        computed. The same empty row is a real compound's honest answer too
        (CID 16132418 has no XLogP), hence the existence check before naming
        which of the two it is.
        """
        if not isinstance(payload, dict):
            return None
        rows = (payload.get("PropertyTable") or {}).get("Properties")
        if not isinstance(rows, list) or not rows:
            return None
        if any(
            isinstance(row, dict) and set(row) - {"CID"} for row in rows if row
        ) or not all(isinstance(row, dict) for row in rows):
            return None
        asked = self._requested_properties(arguments)
        named = ", ".join(asked) if asked else "the requested properties"
        cids = [row.get("CID") for row in rows if row.get("CID") is not None]
        subject = cids[0] if len(cids) == 1 else cids
        if len(cids) == 1 and not self._compound_exists(cids[0]):
            return {
                "status": "error",
                "error": f"PubChem has no compound {subject}.",
                "detail": (
                    "PubChem answered the property request at HTTP 200 with the "
                    "CID and no values, which is how it reports a CID it does "
                    "not hold; its description endpoint reports HTTP 404 for "
                    "the same CID. Check the identifier, or find one with "
                    "PubChem_get_CID_by_compound_name or PubChem_get_CID_by_SMILES."
                ),
            }
        return {
            "status": "error",
            "error": (
                f"PubChem holds compound {subject} but has no value for any of: "
                f"{named}."
            ),
            "detail": (
                "The record exists -- its description endpoint answers -- so "
                "this is a gap in PubChem's computed properties, not a wrong "
                "identifier. Ask for other properties, or read the measured "
                "values with PubChem_get_experimental_properties."
            ),
        }

    def _note_properties_without_a_value(self, payload: dict, arguments: dict) -> dict:
        """Name the requested properties PubChem returned nothing for.

        A row that carries some of the asked-for properties and silently omits
        the rest reads as a complete answer. Measured live: CID 16132418 asked
        for MolecularWeight and XLogP comes back with MolecularWeight only.
        """
        asked = self._requested_properties(arguments)
        if not asked:
            return {}
        rows = (payload.get("PropertyTable") or {}).get("Properties") or []
        answered = set()
        for row in rows:
            if isinstance(row, dict):
                answered |= set(row)
        missing = [
            name
            for name in asked
            if name not in answered and self._PROPERTY_RENAMES.get(name) not in answered
        ]
        if not missing:
            return {}
        return {
            "metadata": {
                "properties_requested": asked,
                "properties_without_a_value": missing,
                "note": (
                    "PubChem returned no value under these names, so they are "
                    "absent from the record rather than zero or empty. A legacy "
                    "SMILES name is answered under PubChem's current one "
                    "(CanonicalSMILES -> ConnectivitySMILES, IsomericSMILES -> "
                    "SMILES) and is not counted here."
                ),
            }
        }

    @staticmethod
    def _page_bounds(arguments: dict, default: int):
        try:
            limit = int(arguments.get("limit") or default)
            offset = int(arguments.get("offset") or 0)
        except (TypeError, ValueError):
            raise ValueError("'limit' and 'offset' must be whole numbers.")
        return max(1, min(limit, MAX_PAGE)), max(0, offset)

    @staticmethod
    def _page_metadata(total: int, returned: int, limit: int, offset: int) -> dict:
        end = offset + returned
        more = returned > 0 and end < total
        return {
            "total_results": total,
            "returned": returned,
            "offset": offset,
            "limit": limit,
            "has_more": more,
            "next_offset": end if more else None,
        }

    @staticmethod
    def _failure(resp) -> dict:
        detail = resp.text
        try:
            detail = resp.json()["Fault"].get("Message", detail)
        except Exception:
            pass
        next_step = PubChemRESTTool._next_step_for(resp)
        if next_step and isinstance(detail, str) and not detail.rstrip().endswith("."):
            detail = f"{detail.rstrip()}."
        return {
            "status": "error",
            "error": f"PubChem API returned HTTP {resp.status_code}",
            "detail": f"{detail}{next_step}",
        }

    @staticmethod
    def _next_step_for(resp) -> str:
        """What to try next when a name lookup finds nothing.

        A misspelled or non-English compound name answered only
        "PubChem API returned HTTP 404" with the detail "No CID found", and
        nothing a caller could act on. PubChem looks a name up in its synonym
        table, which absorbs some misspellings ("acetaminofen" really does
        return CID 1983), so the names that reach this error are the ones
        where a next step helps. The structure-based sibling `_cid_not_found`
        above has said what to try next since Fix-R4A-9; the name path never
        got the same treatment.
        """
        if getattr(resp, "status_code", None) != 404:
            return ""
        if "/compound/name/" not in str(getattr(resp, "url", "") or ""):
            return ""
        return (
            " PubChem looks a name up in its synonym table, so check the "
            "spelling, try a brand name or another synonym, or search by "
            "structure with PubChem_get_CID_by_SMILES."
        )

    def _run_server_page(self, url: str, arguments: dict) -> dict:
        """One page of a list PubChem keeps: only the page is downloaded.

        Enamine alone has 5.2 million substances, 88 MB as one answer.
        """
        try:
            limit, offset = self._page_bounds(arguments, DEFAULT_IDS)
        except ValueError as e:
            return {"status": "error", "error": str(e)}
        namespace, ids = (
            ("substance", "sids")
            if self.endpoint_template.startswith("/substance")
            else ("assay", "aids")
        )
        try:
            resp = requests.get(url, params={"list_return": "listkey"}, timeout=60)
            if resp.status_code != 200:
                return self._failure(resp)
            stored = resp.json()["IdentifierList"]
            total = int(stored["Size"])
            found = []
            if offset < total:
                resp = requests.get(
                    f"{PUBCHEM_BASE_URL}/{namespace}/listkey/{stored['ListKey']}"
                    f"/{ids}/JSON",
                    params={"listkey_start": offset, "listkey_count": limit},
                    timeout=60,
                )
                if resp.status_code != 200:
                    return self._failure(resp)
                found = resp.json()["IdentifierList"][ids[:-1].upper()]
        except requests.Timeout:
            return {
                "status": "error",
                "error": "Request to PubChem PUG-REST timed out, retry later.",
            }
        except (requests.RequestException, KeyError, TypeError, ValueError) as e:
            return {
                "status": "error",
                "error": f"PubChem did not return the list: {type(e).__name__}: {e}",
            }
        return {
            "status": "success",
            "data": {"IdentifierList": {ids[:-1].upper(): found}},
            "metadata": self._page_metadata(total, len(found), limit, offset),
        }

    @staticmethod
    def _cut_search(payload: dict, max_records: int) -> dict:
        ids = (payload.get("IdentifierList") or {}).get("CID") or []
        more = len(ids) > max_records
        if more:
            payload["IdentifierList"]["CID"] = ids[:max_records]
        metadata = {"returned": min(len(ids), max_records), "has_more": more}
        if more:
            metadata["note"] = (
                f"PubChem holds more matches than the {max_records} returned; "
                "raise max_results (up to 10000) to see more."
            )
        return {"status": "success", "data": payload, "metadata": metadata}

    def _page_lists(self, payload: dict, arguments: dict) -> dict:
        """Cut the long lists of an InformationList answer to one page.

        ``fields.page_size_default`` sets the page a caller gets when it asks
        for no limit. Identifier lists are cheap to read in thousands, hence
        DEFAULT_IDS; a list of names is not, so the synonyms config sets its
        own.
        """
        limit, offset = self._page_bounds(
            arguments,
            self.tool_config.get("fields", {}).get("page_size_default", DEFAULT_IDS),
        )
        totals = {}
        for info in (payload.get("InformationList") or {}).get("Information") or []:
            for key, values in info.items():
                if isinstance(values, list):
                    totals[key] = max(totals.get(key, 0), len(values))
                    info[key] = values[offset : offset + limit]
        total = max(totals.values(), default=0)
        metadata = self._page_metadata(
            total, min(limit, max(0, total - offset)), limit, offset
        )
        if len(totals) > 1:
            metadata["total_by_type"] = totals
        return {"status": "success", "data": payload, "metadata": metadata}

    def _page_bioactivity(self, payload: dict, arguments: dict) -> dict:
        """Filter and page the assay table of a compound."""
        limit, offset = self._page_bounds(arguments, DEFAULT_ROWS)
        table = payload.get("Table") or {}
        columns = (table.get("Columns") or {}).get("Column") or []
        rows = table.get("Row") or []

        def column(row, name):
            cells = row.get("Cell") or []
            index = columns.index(name) if name in columns else len(cells)
            return str(cells[index]) if index < len(cells) else ""

        gene = arguments.get("target_gene_id")
        if gene not in (None, ""):
            rows = [r for r in rows if column(r, "Target GeneID") == str(gene)]
        outcomes = Counter(column(r, "Activity Outcome") for r in rows)
        wanted = str(arguments.get("activity_outcome") or "").strip().lower()
        if wanted:
            rows = [r for r in rows if column(r, "Activity Outcome").lower() == wanted]
        page = rows[offset : offset + limit]
        metadata = self._page_metadata(len(rows), len(page), limit, offset)
        # Of all rows, before activity_outcome was applied.
        metadata["outcome_counts"] = dict(outcomes)
        return {
            "status": "success",
            "data": {**payload, "Table": {**table, "Row": page}},
            "metadata": metadata,
        }

    def run(self, arguments: dict):
        arguments = {k: v for k, v in dict(arguments).items() if v is not None}
        # Substance (SID, depositor-level) record lookup is handled separately:
        # it parses the raw PC_Substances payload and merges linked CIDs.
        if self.substance_record:
            return self._run_substance_record(arguments)

        # compound_name alias for name (more intuitive param name)
        if "name" not in arguments and "compound_name" in arguments:
            arguments["name"] = arguments["compound_name"]

        # vendor alias for source (reverse-sourcing tool uses {source} in its URL
        # template; 'vendor' is the more intuitive parameter name for callers).
        if "source" not in arguments and "vendor" in arguments:
            arguments["source"] = arguments["vendor"]

        # 1. Validate required parameters
        for key, prop in self.param_schema.items():
            if prop.get("required", False) and key not in arguments:
                return {"status": "error", "error": f"Parameter '{key}' is required."}

        # 2. Build URL
        use_smiles_post = self._requires_smiles_post(arguments)
        try:
            url = self._build_url(arguments)
        except ValueError as e:
            return {"status": "error", "error": str(e)}

        if self.page_mode == "server":
            return self._run_server_page(url, arguments)

        # 3. Send HTTP GET request
        max_records = None
        try:
            # Increase timeout to 30 seconds and add MaxRecords parameter to limit results
            if "fastsubstructure" in url or "fastsimilarity" in url:
                max_records = max(1, min(int(arguments.get("max_results", 10)), 10000))
                # One more than asked for tells whether the list was cut.
                url += ("&" if "?" in url else "?") + f"MaxRecords={max_records + 1}"

            if use_smiles_post:
                resp = requests.post(
                    url,
                    data={"smiles": arguments["smiles"]},
                    timeout=30,
                )
            else:
                resp = requests.get(url, timeout=30)
        except requests.Timeout:
            return {
                "status": "error",
                "error": "Request to PubChem PUG-REST timed out, try reducing query scope or retry later.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to request PubChem PUG-REST: {str(e)}",
            }

        # 4. Check HTTP status code
        if resp.status_code != 200:
            return self._failure(resp)

        # 5. Determine return type based on URL suffix
        #    Look at the text after the last slash in endpoint_template, like "JSON","PNG","XML","TXT","CSV"
        if self.output_format:
            out_fmt = self.output_format
        else:
            # Strip query parameters before determining format
            endpoint_path = self.endpoint_template.split("?")[0]
            out_fmt = endpoint_path.strip("/").split("/")[-1].upper()

        if out_fmt == "JSON":
            try:
                payload = resp.json()
                sentinel = self._cid_not_found(payload)
                if sentinel:
                    return sentinel
                if "{property_list}" in self.endpoint_template:
                    empty = self._property_values_missing(payload, arguments)
                    if empty:
                        return empty
                    return {
                        "status": "success",
                        "data": payload,
                        **self._note_properties_without_a_value(payload, arguments),
                    }
                if max_records is not None:
                    return self._cut_search(payload, max_records)
                if self.page_mode == "lists":
                    return self._page_lists(payload, arguments)
                if self.page_mode == "bioactivity":
                    return self._page_bioactivity(payload, arguments)
                return {"status": "success", "data": payload}
            except ValueError:
                ct = resp.headers.get("content-type", "")
                return {
                    "status": "error",
                    "error": "Response content cannot be parsed as JSON.",
                    "content_type": ct,
                    "content": resp.text[:200],
                    "retryable": "text/html" in ct
                    or resp.text.lstrip().startswith("<"),
                }
        elif out_fmt in ["XML", "TXT", "CSV", "SDF"]:
            # These are all text formats
            return resp.text
        elif out_fmt in ["PNG", "SVG"]:
            # Raw bytes crash JSON serialization at the CLI/MCP layer
            # (confirmed live: "TypeError: Object of type bytes is not
            # JSON serializable"), so base64-encode it into a proper envelope.
            # A maintenance page also comes with HTTP 200; it is not an image.
            if resp.content.lstrip()[:1] == b"<" and out_fmt == "PNG":
                return {
                    "status": "error",
                    "error": "PubChem returned a web page instead of the image; "
                    "try again later.",
                    "retryable": True,
                }
            return {
                "status": "success",
                "data": {
                    "image_base64": base64.b64encode(resp.content).decode("ascii"),
                    "encoding": "base64",
                    "format": out_fmt.lower(),
                },
            }
        else:
            # Return text for other cases
            return resp.text
