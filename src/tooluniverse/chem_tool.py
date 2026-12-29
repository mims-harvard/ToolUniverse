"""
ChEMBL API Tools

This module provides tools for accessing the ChEMBL database:
- ChEMBLTool: Specialized tool for similarity search
- ChEMBLRESTTool: Generic REST API tool for ChEMBL endpoints
"""

import re
import time
import requests
from urllib.parse import quote
from typing import Any, Dict, Optional

# from rdkit import Chem
from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .generic_drug_name import _is_same_drug, retry_with_generic_name
from .extras import install_hint
from .tool_registry import register_tool
from .http_utils import quote_value, request_with_retry

try:
    from indigo import Indigo

    HAS_INDIGO = True
except ImportError:  # pragma: no cover - optional dependency
    HAS_INDIGO = False

# Query parameters that shape the response rather than filter it, so they are
# absent from ChEMBL's per-resource "filtering" list by design.
_CHEMBL_QUERY_CONTROLS = frozenset({"limit", "offset", "format", "only", "ordering"})

# Argument names _build_params consumes, renames or maps itself, so they are
# never forwarded to ChEMBL under their incoming spelling. Every response-shaping
# control is one of these, hence the union.
_CHEMBL_HANDLED_ARGS = _CHEMBL_QUERY_CONTROLS | frozenset(
    {
        "fields",  # mapped to `only`
        "q",  # mapped to pref_name__icontains
        "query",  # alias for q
        "pref_name__contains",  # mapped to pref_name__icontains
        "mechanism_of_action__contains",  # mapped to __icontains
        "max_results",  # alias for limit
        "chembl_id",
        "target_chembl_id",  # mapped to target_chembl_id__exact
        "assay_chembl_id",  # mapped to assay_chembl_id__exact
        "activity_id",
        "drug_chembl_id",  # mapped to molecule_chembl_id__exact / parent_...
        "molecule_chembl_id",  # alias for drug_chembl_id
        "drug_name",  # not a ChEMBL API param; handled per-tool in run()
        # ChEMBL_get_molecule_targets' own continuation cursor over the activity
        # table: read in run(), never sent, so it must not be mistaken for a
        # filter ChEMBL ignores.
        "activity_offset",
    }
)

# ChEMBL resource name -> the field names it will filter on, read once per
# process from /<resource>/schema.json. A None value records a lookup that could
# not be completed, so it is not retried on every call.
_CHEMBL_FILTER_FIELDS: Dict[str, Optional[set]] = {}


_TARGET_FIELDS = (
    "target_chembl_id,pref_name,organism,target_type,tax_id,species_group_flag"
)
_TARGET_SYNONYM = (
    "target_components__target_component_synonyms__component_synonym__iexact"
)
_MOLECULE_SYNONYM = "molecule_synonyms__molecule_synonym__iexact"


def _no_molecule_has_the_name(data: Any, params: Dict[str, Any]) -> bool:
    return (
        bool(params.get("pref_name__icontains"))
        and isinstance(data, dict)
        and data.get("molecules") == []
        # An empty page past the last match is not a missing name.
        and not (data.get("page_meta") or {}).get("total_count")
    )


@register_tool("ChEMBLRESTTool")
class ChEMBLRESTTool(BaseTool):
    """
    Generic ChEMBL REST API tool.
    Wrapper for ChEMBL API endpoints defined in chembl_tools.json.
    Supports all ChEMBL data resources: molecules, targets, assays, activities, drugs, etc.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.base_url = "https://www.ebi.ac.uk/chembl/api/data"
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "application/json", "User-Agent": "ToolUniverse/1.0"}
        )
        self.timeout = 30

    def _build_url(self, args: Dict[str, Any]) -> str:
        """Build URL from endpoint template and arguments"""
        endpoint_template = self.tool_config.get("fields", {}).get("endpoint", "")
        tool_name = self.tool_config.get("name", "")

        if endpoint_template:
            url = endpoint_template
            # Feature-120B-003: normalize molecule_chembl_id → chembl_id for URL template
            if (
                "{chembl_id}" in url
                and "chembl_id" not in args
                and "molecule_chembl_id" in args
            ):
                args = dict(args, chembl_id=args["molecule_chembl_id"])
            # Replace placeholders in URL
            for k, v in args.items():
                url = url.replace(f"{{{k}}}", quote_value(v))
            # Fix-R40A-1: ChEMBL_search_similarity's endpoint template
            # (/similarity/{smiles}/{threshold}.json) has a path placeholder
            # that this loop never fills unless the caller explicitly
            # supplies it -- confirmed live a caller omitting "threshold"
            # (relying on its own schema "default": 80) got a literal
            # "{threshold}" left in the URL and a 404, unlike BaseRESTTool's
            # _build_url which already falls back to schema defaults for
            # unfilled placeholders. Mirror that behavior here.
            for key, prop in (
                self.tool_config.get("parameter", {}).get("properties", {}).items()
            ):
                placeholder = f"{{{key}}}"
                if (
                    placeholder in url
                    and isinstance(prop, dict)
                    and "default" in prop
                    and prop["default"] is not None
                ):
                    url = url.replace(placeholder, str(prop["default"]))
            # Feature-31A-03 fix: /drug.json does not support pref_name__icontains filtering
            # (ChEMBL server silently ignores it). When a name query is given, route to
            # /molecule.json which supports full text filtering.
            if url.endswith("/drug.json") and (
                args.get("query") or args.get("q") or args.get("pref_name__contains")
            ):
                url = url.replace("/drug.json", "/molecule.json")
            # If URL doesn't start with http, prepend base_url
            if not url.startswith("http"):
                url = self.base_url + url
            return url

        # Build URL based on tool name patterns
        if tool_name.startswith("ChEMBL_get_molecule"):
            # Feature-120B-003: accept molecule_chembl_id as alias for chembl_id
            chembl_id = args.get("chembl_id") or args.get("molecule_chembl_id", "")
            if chembl_id:
                return f"{self.base_url}/molecule/{chembl_id}.json"
        elif tool_name.startswith("ChEMBL_get_target"):
            target_id = args.get("target_chembl_id", "")
            if target_id:
                return f"{self.base_url}/target/{target_id}.json"
        elif tool_name.startswith("ChEMBL_get_assay"):
            assay_id = args.get("assay_chembl_id", "")
            if assay_id:
                return f"{self.base_url}/assay/{assay_id}.json"
        elif tool_name.startswith("ChEMBL_get_activity"):
            activity_id = args.get("activity_id", "")
            if activity_id:
                return f"{self.base_url}/activity/{activity_id}.json"
        elif tool_name.startswith("ChEMBL_get_drug"):
            drug_id = args.get("drug_chembl_id", "")
            if drug_id:
                return f"{self.base_url}/drug/{drug_id}.json"

        return self.base_url

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build query parameters for ChEMBL API"""
        params = {}
        self.tool_config.get("name", "")

        # ChEMBL API uses query parameters for filtering
        # Common parameters: limit, offset, format, ordering
        # max_results is an alias for limit
        if "max_results" in args and "limit" not in args:
            params["limit"] = args["max_results"]
        if "limit" in args:
            params["limit"] = args["limit"]
        if "offset" in args:
            params["offset"] = args["offset"]
        if "format" in args:
            params["format"] = args["format"]
        else:
            # Feature-26B-07: for image endpoints, apply default "svg" from the JSON
            # schema rather than "json" (image endpoints don't accept format=json).
            tool_name = self.tool_config.get("name", "")
            endpoint = self.tool_config.get("fields", {}).get("endpoint", "")
            is_image = (
                "get_molecule_image" in tool_name.lower() or "/image/" in endpoint
            )
            if is_image:
                # Apply the JSON schema default for image format
                schema_props = (
                    self.tool_config.get("parameter", {})
                    .get("properties", {})
                    .get("format", {})
                )
                params["format"] = schema_props.get("default", "svg")
            else:
                params["format"] = "json"
        # Optional field projection to reduce payload size on heavy endpoints.
        # ChEMBL supports projection via the `only` query parameter.
        # We accept ToolUniverse argument name `fields` and map it to `only`.
        # Power users can also pass `only` directly.
        only_value = args.get("only", None)
        fields_value = args.get("fields", None)
        projection_value = only_value if only_value is not None else fields_value
        if projection_value is not None:
            if isinstance(projection_value, (list, tuple)):
                params["only"] = ",".join(str(f) for f in projection_value)
            else:
                params["only"] = str(projection_value)
        if "ordering" in args:
            params["ordering"] = args["ordering"]

        # Feature-26B-03/13: Map `q` to `pref_name__icontains` so that intuitive
        # text searches work (ChEMBL uses field__lookup syntax, not q=).
        # Also map `query` and `pref_name__contains` as aliases.
        name_query = (
            args.get("q") or args.get("query") or args.get("pref_name__contains")
        )
        if name_query is not None:
            params["pref_name__icontains"] = name_query

        # Feature-30B-05: Map `drug_chembl_id` to `molecule_chembl_id__exact` so
        # ChEMBL_get_drug_mechanisms accepts the same ID param as ChEMBL_get_drug.
        # Feature-32B-07: Also accept `molecule_chembl_id` as an alias.
        # Feature-39A-01: Also accept `chembl_id` as a common alias.
        # Feature-40B-02: For mechanism endpoints, use `parent_molecule_chembl_id` — the
        # /mechanism.json endpoint indexes records by the parent/active molecule, not
        # individual salt/prodrug forms. molecule_chembl_id__exact returns 0 results.
        drug_id = (
            args.get("drug_chembl_id")
            or args.get("molecule_chembl_id")
            or args.get("chembl_id")
        )
        tool_name_local = self.tool_config.get("name", "")
        if drug_id is not None:
            if tool_name_local in (
                "ChEMBL_get_drug_mechanisms",
                "ChEMBL_search_mechanisms",
            ):
                params["parent_molecule_chembl_id"] = drug_id
            else:
                params["molecule_chembl_id__exact"] = drug_id

        # Map target_chembl_id and assay_chembl_id to __exact API params
        # when used as query filters (not as URL path components)
        target_id = args.get("target_chembl_id")
        # Feature-120B-001: only exclude ChEMBL_get_target (single lookup via URL path
        # template {target_chembl_id}, substituted in _build_url). Every other tool,
        # including ChEMBL_search_targets, queries /target.json with no path template,
        # so target_chembl_id must be mapped to the __exact query filter or it is
        # silently dropped entirely (Fix-T2A-004).
        if target_id is not None and tool_name_local != "ChEMBL_get_target":
            params["target_chembl_id__exact"] = target_id

        assay_id = args.get("assay_chembl_id")
        if assay_id is not None and not tool_name_local.startswith("ChEMBL_get_assay"):
            params["assay_chembl_id__exact"] = assay_id

        # Feature-79A: mechanism_of_action__contains → __icontains for case-insensitive search
        moa_filter = args.get("mechanism_of_action__contains")
        if moa_filter is not None:
            params["mechanism_of_action__icontains"] = moa_filter

        # Add any filter parameters (ChEMBL uses field__filter syntax)
        # e.g., molecule_chembl_id__exact, pref_name__icontains
        for key, value in args.items():
            if key not in _CHEMBL_HANDLED_ARGS and value is not None:
                params[key] = value

        # ChEMBL_get_compound_record_activities requires compound_record_id__exact,
        # but /activity.json names that column `record_id` and ignores the other
        # spelling: ?compound_record_id__exact=1 and no filter at all both return
        # activity_id 31863 first, while ?record_id=1 returns 57025. The tool's own
        # required parameter therefore returned the whole activity table. Skipped
        # for ChEMBL_get_compound_record, where the same name is a path segment
        # (/compound_record/{compound_record_id}.json) and already selects the row.
        endpoint = self.tool_config.get("fields", {}).get("endpoint", "")
        if "{compound_record_id}" not in endpoint:
            record_id = params.pop("compound_record_id__exact", None)
            plain = params.pop("compound_record_id", None)
            record_id = record_id if record_id is not None else plain
            if record_id is not None:
                params["record_id"] = record_id

        return params

    def _resource_name(self, url: str) -> Optional[str]:
        """ChEMBL resource being queried, e.g. 'assay' for /assay.json.

        Read from the built URL rather than the configured endpoint because
        _build_url can reroute (/drug.json becomes /molecule.json for name
        queries) and the resource decides which filter list applies.
        """
        path = url.split("?")[0].replace(self.base_url, "")
        segments = [seg for seg in path.split("/") if seg]
        if not segments:
            return None
        return segments[0].split(".")[0] or None

    def _upstream_filter_fields(self, url: str) -> Optional[set]:
        """Field names ChEMBL will actually filter this resource on, or None.

        ChEMBL publishes them per resource at /<resource>/schema.json under
        "filtering" -- the authoritative answer to "is this a real filter?".
        Fetched at most once per resource per process. None means the lookup was
        unavailable; it is cached too, so a resource ChEMBL will not describe
        does not cost a request per call. Retries first, because a negative
        entry disables the check for that resource for the rest of the process
        and a single transient 5xx should not buy that.
        """
        resource = self._resource_name(url)
        if not resource:
            return None
        if resource in _CHEMBL_FILTER_FIELDS:
            return _CHEMBL_FILTER_FIELDS[resource]
        fields = None
        try:
            resp = request_with_retry(
                self.session,
                "GET",
                f"{self.base_url}/{resource}/schema.json",
                timeout=self.timeout,
                max_attempts=3,
                backoff_seconds=0.5,
            )
            resp.raise_for_status()
            filtering = resp.json().get("filtering")
            if isinstance(filtering, dict) and filtering:
                fields = set(filtering)
        except Exception:
            fields = None
        _CHEMBL_FILTER_FIELDS[resource] = fields
        return fields

    def _inert_filters(self, params: Dict[str, Any], url: str) -> list:
        """Query parameters ChEMBL will drop instead of filtering on.

        ChEMBL ignores query parameters it does not recognise and answers with
        the whole unfiltered resource. Verified live against /target.json: no
        filter, `species=Schistosoma+mansoni` and `bananaparam=x` all return the
        identical `total_count` of 18552 with Homo sapiens rows on top. Sent
        verbatim, a caller's misspelled or invented filter therefore comes back
        as `status: success` over a table answering a different question than the
        one asked.

        This does not subsume the per-tool guards in run(): they catch cases this
        cannot see. `drug_name` never reaches the query at all, `target_chembl_id`
        IS a real /mechanism filter that returns the wrong records for another
        reason, and ChEMBL_get_drug_mechanisms rejects the *absence* of a filter.
        Do not delete them believing this covers them.

        Judged against ChEMBL's own filter list rather than the tool config,
        because the two disagree in both directions and each direction is a live
        defect: `assay_organism` is a real /assay.json filter that
        ChEMBL_search_assays does not declare, while `organism__icontains` looks
        like filter syntax but `organism` is not an /assay.json field, so ChEMBL
        drops it exactly like `bananaparam`. Only the part before `__` is
        checked -- an unrecognised lookup on a real field fails loudly upstream
        (`organism__bogus` on /target.json returns an error_message body), so it
        cannot pass itself off as an unfiltered success.

        The built query is checked rather than the caller's arguments so that
        names _build_params rewrites are covered too: `target_chembl_id` becomes
        `target_chembl_id__exact`, which /binding_site.json and
        /protein_classification.json do not filter on -- both returned their
        whole table (905 protein classifications, filtered and unfiltered alike)
        for the target ID in their own shipped test_examples.

        When the upstream list is unavailable, nothing is reported: a network
        failure must not turn working queries into errors.
        """
        # Endpoint templates such as /similarity/{smiles}/{threshold}.json carry
        # these in the path, where they select the resource rather than filter
        # it. _build_params also copies them into the query string, where ChEMBL
        # ignores them -- harmlessly, since the path already applied them.
        endpoint = self.tool_config.get("fields", {}).get("endpoint", "")
        path_keys = set(re.findall(r"\{(\w+)\}", endpoint))
        # _build_params sends these two as molecule_chembl_id__exact as well. In
        # a get-by-ID call the path has already used them, and looking up the
        # filter list only for that cost ChEMBL_get_molecule 11 to 16 s.
        if path_keys & {"chembl_id", "drug_chembl_id"}:
            path_keys.add("molecule_chembl_id")
        candidates = [
            key
            for key in params
            if key not in _CHEMBL_QUERY_CONTROLS and key.split("__")[0] not in path_keys
        ]
        # Decided before the schema is fetched: a get-by-ID call carries nothing
        # but controls and path segments, so there is provably nothing to report
        # and no reason to spend a round-trip learning that.
        if not candidates:
            return []
        filterable = self._upstream_filter_fields(url)
        if not filterable:
            return []
        return sorted(key for key in candidates if key.split("__")[0] not in filterable)

    def _extract_parent_chembl_id(self, mol: dict) -> Optional[str]:
        """Extract the parent ChEMBL ID from a molecule record."""
        mol_id = mol.get("molecule_chembl_id")
        # Feature-45B-07: prefer the parent compound over salt/formulation entries.
        hierarchy = mol.get("molecule_hierarchy") or {}
        parent_id = hierarchy.get("parent_chembl_id")
        if parent_id and parent_id != mol_id:
            return parent_id
        return mol_id

    def _fetch_parent_chembl_id(self, chembl_id: str) -> Optional[str]:
        """Resolve a ChEMBL molecule id to its parent (active-moiety) id.

        /mechanism.json indexes records under the PARENT molecule, but
        ChEMBL_search_drugs hands back the salt/child id (e.g. dolutegravir
        CHEMBL1213165, parent CHEMBL1229211), so a mechanism query on the child
        matched nothing. Fetch the molecule record and return its parent id, or
        None if it has no distinct parent / the lookup fails."""
        base = f"{self.base_url}/molecule/{chembl_id}.json"
        headers = {"Accept": "application/json", "User-Agent": "ToolUniverse/1.0"}
        try:
            resp = request_with_retry(
                self.session, "GET", base, headers=headers, timeout=20
            )
            resp.raise_for_status()
            parent = self._extract_parent_chembl_id(resp.json())
            return parent if parent and parent != chembl_id else None
        except Exception:
            return None

    def _molecule_named(
        self, drug_name: str, failures: Optional[list] = None
    ) -> Optional[dict]:
        """The ChEMBL molecule whose preferred name or synonym is ``drug_name``.

        None when no name holds the text, or when a lookup failed (each failure is
        recorded in ``failures``). Raises ``NotOneRecord`` when it is only part of
        other molecules' names -- a partial search answers "insulin" with INSULIN
        LISPRO first -- or a synonym of several molecules.
        """
        failures = [] if failures is None else failures
        molecules = []
        for field, limit in (
            ("pref_name__iexact", 20),
            # Brand names (Gleevec) are synonyms, never the preferred name.
            (_MOLECULE_SYNONYM, 20),
            # Only to tell which molecules the text is part of the name of.
            ("pref_name__icontains", 20),
        ):
            try:
                resp = request_with_retry(
                    self.session,
                    "GET",
                    f"{self.base_url}/molecule.json",
                    params={field: drug_name, "format": "json", "limit": limit},
                    headers={
                        "Accept": "application/json",
                        "User-Agent": "ToolUniverse/1.0",
                    },
                    timeout=20,
                )
                resp.raise_for_status()
                molecules = resp.json().get("molecules") or []
            except Exception as e:
                # A failed lookup is not a miss: the caller reports these
                # instead of "not found in ChEMBL".
                failures.append(str(e) or type(e).__name__)
                continue
            if not molecules:
                continue
            try:
                return the_one_named(
                    drug_name,
                    molecules,
                    (
                        lambda m: [m.get("pref_name")],
                        lambda m: [
                            s.get("molecule_synonym")
                            for s in m.get("molecule_synonyms") or []
                        ],
                        # A salt of it: both lead to the same parent molecule.
                        lambda m: (
                            [drug_name]
                            if _is_same_drug(m.get("pref_name") or "", drug_name)
                            else []
                        ),
                    ),
                    id_of=self._extract_parent_chembl_id,
                    describe=lambda m: (
                        f"{m.get('pref_name')} ({m.get('molecule_chembl_id')})"
                    ),
                    what="ChEMBL molecules",
                    pass_instead="Pass the drug_chembl_id of the one you mean.",
                )[0]
            except NotOneRecord:
                # An exact lookup that failed leaves the question open.
                if not failures:
                    raise
        return None

    def _get_page(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        response = request_with_retry(
            self.session,
            "GET",
            url,
            params=params,
            timeout=self.timeout,
            max_attempts=3,
            backoff_seconds=0.5,
        )
        response.raise_for_status()
        return response.json()

    def _targets_called(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Targets whose gene symbol or synonym is the name, then name matches.

        ChEMBL's preferred names are protein names: "EGFR" is part of six of
        them, VEGFR1 mRNA among them, and not of CHEMBL203, "Epidermal growth
        factor receptor". The symbol is a synonym of the target's component.
        """
        name = params["pref_name__icontains"]
        limit, offset = int(params.get("limit", 20)), int(params.get("offset", 0))
        filters = {
            key: value
            for key, value in params.items()
            if key not in ("pref_name__icontains", "limit", "offset", "only")
        }
        brief = {**filters, "only": _TARGET_FIELDS, "limit": 1000}
        by_symbol = self._get_page(url, {**brief, _TARGET_SYNONYM: name})["targets"]
        by_name = {**brief, "pref_name__icontains": name}
        named = self._get_page(url, by_name)
        by_symbol.sort(
            key=lambda t: (
                t["target_type"] != "SINGLE PROTEIN",
                t["organism"] != "Homo sapiens",
            )
        )
        found = {t["target_chembl_id"]: t for t in by_symbol + named["targets"]}
        named_total, read = named["page_meta"]["total_count"], len(named["targets"])
        # "kinase" is in 1,351 names and ChEMBL sends at most 1,000 at a time.
        while read < named_total and len(found) < offset + limit:
            more = self._get_page(url, {**by_name, "offset": read})["targets"]
            if not more:
                break
            read += len(more)
            for target in more:
                found.setdefault(target["target_chembl_id"], target)
        page = list(found)[offset : offset + limit]
        targets = [found[target_id] for target_id in page]
        if page and params["only"] != _TARGET_FIELDS:
            wanted = self._get_page(
                url,
                {
                    **filters,
                    "only": f"target_chembl_id,{params['only']}",
                    "target_chembl_id__in": ",".join(page),
                    "limit": limit,
                },
            )
            targets = sorted(
                wanted["targets"], key=lambda t: page.index(t["target_chembl_id"])
            )
        total = len(found) + named_total - read
        end = offset + len(page)
        page_meta = {
            "limit": limit,
            "offset": offset,
            "total_count": total,
            "next": f"offset={end}" if page and end < total else None,
            "previous": f"offset={max(0, offset - limit)}" if offset else None,
        }
        return {
            "status": "success",
            "data": {"targets": targets, "page_meta": page_meta},
            "url": url,
            "page_meta": page_meta,
            "count": len(targets),
            "metadata": {
                "matched_by_gene_symbol_or_synonym": len(by_symbol),
                "order": (
                    "Targets whose gene symbol or synonym is the search text come "
                    "first, single human proteins before the rest, then targets "
                    "whose name contains it."
                ),
            },
        }

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the ChEMBL API call"""
        try:
            url = self._build_url(arguments)
            params = self._build_params(arguments)
            tool_name = self.tool_config.get("name", "")
            looked_up = None

            # Feature-39A-01: ChEMBL_get_drug_mechanisms — validate at least one molecule
            # filter is present; without it the ChEMBL API returns all mechanisms
            # in the database (misleading success with random data).
            if tool_name == "ChEMBL_get_drug_mechanisms":
                mol_id = (
                    arguments.get("drug_chembl_id")
                    or arguments.get("molecule_chembl_id")
                    or arguments.get("chembl_id")
                    or arguments.get("molecule_chembl_id__exact")
                    or arguments.get("drug_chembl_id__exact")  # Feature-40A-01
                )
                # Feature-45A-05: when mol_id came from drug_chembl_id__exact (or other aliases),
                # it is not yet mapped to drug_chembl_id in arguments, so _build_params
                # still sends drug_chembl_id__exact=... as a raw API param that /mechanism.json
                # doesn't recognize — causing all 7568 mechanisms to be returned.
                # Fix: rebuild params after ensuring drug_chembl_id is set.
                if mol_id and not arguments.get("drug_chembl_id"):
                    arguments = dict(arguments)
                    arguments["drug_chembl_id"] = mol_id
                    # Both `__exact` aliases have to be dropped, not just
                    # superseded: rebuilding while either is still in
                    # `arguments` sends it alongside the correct
                    # parent_molecule_chembl_id. `drug_chembl_id__exact` is not
                    # a /mechanism filter so it is merely discarded, but
                    # `molecule_chembl_id__exact` IS one, and ANDing it with the
                    # parent filter drops the mechanisms recorded against other
                    # salt forms: CHEMBL20 answers 8 mechanisms via
                    # drug_chembl_id and 4 via molecule_chembl_id__exact, same
                    # drug, both status:success. Verified upstream --
                    # parent_molecule_chembl_id=CHEMBL1382 returns 2 rows,
                    # adding molecule_chembl_id__exact=CHEMBL1382 returns 0.
                    arguments.pop("drug_chembl_id__exact", None)
                    arguments.pop("molecule_chembl_id__exact", None)
                    params = self._build_params(arguments)

                if not mol_id:
                    # Feature-42A-01: auto-lookup ChEMBL ID by drug_name if provided
                    drug_name = arguments.get("drug_name")
                    if drug_name:
                        failures: list = []
                        try:
                            molecule = self._molecule_named(drug_name, failures)
                        except NotOneRecord as error:
                            return {"status": "error", "error": str(error)}
                        if not molecule and failures:
                            # Each lookup covers names the others do not, so
                            # one that failed leaves the question open.
                            return {
                                "status": "error",
                                "error": f"Could not look up drug '{drug_name}': "
                                f"ChEMBL did not answer ({failures[-1]}). This is "
                                "not a 'not found'; retry later.",
                            }
                        if molecule:
                            mol_id = self._extract_parent_chembl_id(molecule)
                            looked_up = {
                                "drug_name": drug_name,
                                "used": mol_id,
                                "matched_molecule": (
                                    f"{molecule.get('pref_name')} "
                                    f"({molecule.get('molecule_chembl_id')})"
                                ),
                            }
                            arguments = dict(arguments)
                            arguments["drug_chembl_id"] = mol_id
                            params = self._build_params(arguments)
                        else:
                            return {
                                "status": "error",
                                "error": f"Drug '{drug_name}' not found in ChEMBL database. "
                                "Try ChEMBL_search_molecules or ChEMBL_search_drugs to find the ChEMBL ID first.",
                            }
                    else:
                        return {
                            "status": "error",
                            "error": "drug_chembl_id is required for ChEMBL_get_drug_mechanisms. "
                            "Provide the ChEMBL ID (e.g., 'CHEMBL25' for aspirin) or drug_name "
                            "for automatic lookup (e.g., 'trastuzumab', 'lapatinib'). "
                            "Aliases accepted: drug_chembl_id, molecule_chembl_id, chembl_id.",
                        }

            # Feature-40B-03: ChEMBL_search_mechanisms — drug_name is not a valid ChEMBL
            # API parameter; it is silently ignored, returning unrelated mechanisms.
            # Feature-41B-01: query/pref_name__icontains is also silently ignored by
            # /mechanism.json endpoint — catch it here and return a helpful error.
            if tool_name == "ChEMBL_search_mechanisms":
                # target_chembl_id is silently ignored by /mechanism.json
                target_id = arguments.get("target_chembl_id")
                if target_id:
                    return {
                        "status": "error",
                        "error": f"target_chembl_id='{target_id}' is not supported for "
                        "ChEMBL_search_mechanisms. The /mechanism.json endpoint ignores "
                        "target-based filters. To find mechanisms for a target: "
                        "(1) use ChEMBL_search_activities with target_chembl_id to find "
                        "drugs acting on the target, then (2) use ChEMBL_get_drug_mechanisms "
                        "with the drug_chembl_id. Alternatively, filter by "
                        "mechanism_of_action__icontains (e.g., 'DPP4 inhibitor').",
                    }

                drug_name = arguments.get("drug_name")
                query_name = arguments.get("query") or arguments.get("q")
                if drug_name or query_name:
                    bad_param = (
                        f"drug_name='{drug_name}'"
                        if drug_name
                        else f"query='{query_name}'"
                    )
                    return {
                        "status": "error",
                        "error": f"{bad_param} is not supported for ChEMBL_search_mechanisms. "
                        "The /mechanism.json endpoint ignores name-based filters. "
                        "To search mechanisms by drug name: (1) find the ChEMBL ID with "
                        "ChEMBL_search_molecules or ChEMBL_search_drugs, then (2) use "
                        "drug_chembl_id (e.g., 'CHEMBL3137343' for pembrolizumab). "
                        "Alternatively, filter by mechanism_of_action__contains (e.g., 'PD-1').",
                    }

            # Placed after the tool-specific guards above, so it validates the
            # query actually about to be sent (ChEMBL_get_drug_mechanisms
            # rebuilds `params` in that block) and so a request rejected without
            # ever contacting ChEMBL does not first pay for a schema lookup.
            inert = self._inert_filters(params, url)
            if inert:
                resource = self._resource_name(url)
                filterable = self._upstream_filter_fields(url)
                return {
                    "status": "error",
                    "error": (
                        f"{', '.join(inert)} "
                        f"{'is not a filter' if len(inert) == 1 else 'are not filters'} "
                        f"ChEMBL applies to /{resource}. ChEMBL ignores query "
                        "parameters it does not recognise and returns the whole "
                        "unfiltered table, so this request would have succeeded while "
                        f"answering a different question. /{resource} filters on: "
                        f"{', '.join(sorted(filterable))} -- each usable directly or "
                        "with a lookup suffix such as '__icontains'."
                    ),
                }

            # Feature-36A-01: ChEMBL_get_molecule_targets — the /target.json endpoint
            # does NOT support molecule_chembl_id__exact filtering (silently ignored).
            # Correct approach: query /activity.json?molecule_chembl_id=X and
            # deduplicate the target fields from the activity records.
            if tool_name == "ChEMBL_get_molecule_targets":
                mol_id = (
                    arguments.get("molecule_chembl_id__exact")
                    or arguments.get("molecule_chembl_id")
                    # ChEMBL_get_molecule names this same identifier `chembl_id`,
                    # so chaining its output into this tool otherwise failed
                    # parameter validation on the ID you just looked up.
                    or arguments.get("chembl_id")
                )
                if mol_id:
                    # The targets are deduplicated out of activity records, so
                    # one page of activities is not one page of targets: aspirin
                    # (CHEMBL25) has 4087 activity rows against 356 distinct
                    # targets, and the single 500-row request this used to make
                    # found 42 of them -- returned as `count: 42` with nothing
                    # saying the list was a fragment, under a description that
                    # promises "all unique targets". Page through the activities
                    # instead, up to a bounded number of requests, and say so
                    # when even that was not enough.
                    activity_url = self.base_url + "/activity.json"
                    try:
                        target_limit = int(arguments.get("limit") or 500)
                    except (TypeError, ValueError):
                        target_limit = 500
                    target_limit = max(1, target_limit)
                    page_size = 1000  # ChEMBL's maximum page size
                    max_pages = 10  # 10,000 activity rows
                    # /activity.json answers a 1,000-row page in anything from 4
                    # to 40 s, so a row cap alone cannot bound the call. Stop
                    # asking for more pages once this much time has gone and say
                    # what was covered.
                    budget_seconds = 60.0
                    deadline = time.monotonic() + budget_seconds
                    seen = set()
                    targets = []
                    try:
                        start_offset = max(
                            0, int(arguments.get("activity_offset") or 0)
                        )
                    except (TypeError, ValueError):
                        start_offset = 0
                    offset = start_offset
                    total_activities = None
                    scanned = 0
                    pages = 0
                    resp = None
                    while pages < max_pages:
                        act_params = {
                            "molecule_chembl_id": mol_id,
                            "limit": page_size,
                            "offset": offset,
                            "format": "json",
                            "only": "target_chembl_id,target_pref_name,target_organism,target_tax_id",
                        }
                        resp = request_with_retry(
                            self.session,
                            "GET",
                            activity_url,
                            params=act_params,
                            timeout=self.timeout,
                            max_attempts=3,
                        )
                        resp.raise_for_status()
                        act_data = resp.json()
                        activities = act_data.get("activities", [])
                        page_meta = act_data.get("page_meta") or {}
                        if total_activities is None:
                            total_activities = page_meta.get("total_count")
                        scanned += len(activities)
                        pages += 1
                        for act in activities:
                            tid = act.get("target_chembl_id")
                            if tid and tid not in seen:
                                seen.add(tid)
                                targets.append(
                                    {
                                        "target_chembl_id": tid,
                                        "pref_name": act.get("target_pref_name"),
                                        "organism": act.get("target_organism"),
                                    }
                                )
                        if len(activities) < page_size or not page_meta.get("next"):
                            break
                        if time.monotonic() > deadline:
                            break
                        offset += page_size

                    activities_complete = total_activities is None or (
                        start_offset + scanned >= total_activities
                    )
                    targets_found = len(targets)
                    returned = targets[:target_limit]
                    result = {
                        "status": "success",
                        "data": {"targets": returned},
                        "molecule_chembl_id": mol_id,
                        "count": len(returned),
                        "targets_found": targets_found,
                        "activities_scanned": scanned,
                        "activity_offset": start_offset,
                        "total_activities": total_activities,
                        "complete": activities_complete
                        and targets_found == len(returned),
                        "url": resp.url if resp is not None else activity_url,
                    }
                    notes = []
                    if not activities_complete:
                        result["next_activity_offset"] = start_offset + scanned
                        notes.append(
                            f"Scanned activity records {start_offset}-"
                            f"{start_offset + scanned} of {total_activities} for "
                            f"{mol_id} (the cap is {max_pages} pages of {page_size} or "
                            f"{int(budget_seconds)} s of paging, whichever comes first); "
                            "further targets may exist. Call again with "
                            f"activity_offset={start_offset + scanned} to continue from "
                            "where this stopped, and merge the target lists."
                        )
                    if targets_found > len(returned):
                        notes.append(
                            f"{targets_found} distinct targets were found; the first "
                            f"{len(returned)} are returned because limit={target_limit}. "
                            "Raise `limit` for the rest."
                        )
                    if notes:
                        result["note"] = " ".join(notes)
                    return result
                return {
                    "status": "error",
                    "error": "molecule_chembl_id__exact or molecule_chembl_id is required",
                }

            if tool_name == "ChEMBL_search_targets":
                # A whole target record lists every synonym and cross-reference
                # of its proteins: 20 of them took 335 KB and up to 145 seconds.
                params.setdefault("only", _TARGET_FIELDS)
                if params.get("pref_name__icontains"):
                    return self._targets_called(url, params)

            # Check if this is an image endpoint
            is_image_endpoint = (
                "get_molecule_image" in tool_name.lower() or "/image/" in url
            )

            response = request_with_retry(
                self.session,
                "GET",
                url,
                params=params,
                timeout=self.timeout,
                max_attempts=3,
                backoff_seconds=0.5,
            )
            response.raise_for_status()

            # Handle image endpoints differently
            if is_image_endpoint:
                content_type = response.headers.get("Content-Type", "")
                if "image" in content_type or "svg" in content_type:
                    # Return the image URL and content type for binary data
                    return {
                        "status": "success",
                        "data": f"Image data available at URL (Content-Type: {content_type})",
                        "url": response.url,
                        "content_type": content_type,
                        "image_size_bytes": len(response.content),
                    }

            # A non-JSON format was offered in the schema and then parsed as
            # JSON: `format: "xml"` and `format: "yaml"` both answer HTTP 200
            # with an XML or YAML body (verified live), and `response.json()`
            # turned every one of those answers into "Expecting value: line 1
            # column 1". Hand the body back as text instead.
            requested_format = str(params.get("format", "json")).lower()
            if requested_format not in ("json", ""):
                return {
                    "status": "success",
                    "data": response.text,
                    "format": requested_format,
                    "content_type": response.headers.get("Content-Type"),
                    "url": response.url,
                    "note": (
                        f"Returned as {requested_format} text, exactly as ChEMBL "
                        "sent it; omit `format` for parsed JSON."
                    ),
                }

            data = response.json()
            by_synonym = None
            if _no_molecule_has_the_name(data, params):
                # "Gleevec" is in no preferred name, only among the synonyms.
                name = params["pref_name__icontains"]
                again = {k: v for k, v in params.items() if k != "pref_name__icontains"}
                data = self._get_page(url, {**again, _MOLECULE_SYNONYM: name})
                if data.get("molecules"):
                    by_synonym = f"Matched '{name}' as a synonym or trade name."

            response_data = {
                "status": "success",
                "data": data,
                "url": response.url,
            }
            if by_synonym:
                response_data["metadata"] = {"note": by_synonym}
            if looked_up:
                # A brand name or synonym leads to a molecule of another name.
                response_data.setdefault("metadata", {})["resolved_molecule"] = (
                    looked_up
                )

            # Extract count if available (ChEMBL pagination)
            if isinstance(data, dict):
                if "page_meta" in data:
                    response_data["page_meta"] = data["page_meta"]
                if "page" in data:
                    response_data["pagination"] = data["page"]

            # Count results if it's a list or has a results key
            if isinstance(data, list):
                response_data["count"] = len(data)
            elif isinstance(data, dict):
                # ChEMBL often returns data in a key matching the resource name
                for key in [
                    "molecules",
                    "targets",
                    "assays",
                    "activities",
                    "drugs",
                    "mechanisms",
                    "indications",
                    "binding_sites",
                ]:
                    if key in data and isinstance(data[key], list):
                        response_data["count"] = len(data[key])
                        break

            # Feature-DecB-1: ChEMBL REST returns name-search results ordered by
            # ascending molecule_chembl_id, not by match quality. A metabolite or
            # salt form with a lower ChEMBL ID therefore outranks the exact-name
            # parent drug: query="omeprazole" puts OMEPRAZOLE SULFONE (CHEMBL1344,
            # a metabolite) at index 0 and the real drug OMEPRAZOLE (CHEMBL1503)
            # at index 1, so a caller taking molecules[0] silently gets the wrong
            # structure. Promote exact pref_name (then exact synonym) matches to
            # the front. Stable sort preserves ChEMBL's native order within each
            # group, so no information is lost.
            if isinstance(data, dict) and isinstance(data.get("molecules"), list):
                name_q = (
                    params.get("pref_name__icontains")
                    or params.get("pref_name__iexact")
                    or arguments.get("query")
                    or arguments.get("q")
                )
                molecules = data["molecules"]
                if name_q and len(molecules) > 1:
                    nq = str(name_q).strip().lower()

                    def _match_rank(mol):
                        pref = (mol.get("pref_name") or "").strip().lower()
                        if pref == nq:
                            return 0
                        synonyms = mol.get("molecule_synonyms") or []
                        for syn in synonyms:
                            if (
                                isinstance(syn, dict)
                                and (syn.get("molecule_synonym") or "").strip().lower()
                                == nq
                            ):
                                return 1
                        return 2

                    top_before = molecules[0].get("molecule_chembl_id")
                    molecules.sort(key=_match_rank)
                    if (
                        molecules[0].get("molecule_chembl_id") != top_before
                        and _match_rank(molecules[0]) < 2
                    ):
                        response_data.setdefault("metadata", {})["reordered"] = (
                            f"Results reordered so exact name matches for '{name_q}' "
                            "appear first; ChEMBL's native order is ascending "
                            "molecule_chembl_id, which can rank a metabolite or salt "
                            "form above the named drug."
                        )

            # ChEMBL_get_drug_mechanisms: /mechanism.json indexes records under
            # the PARENT molecule. A caller who passes a salt/child id -- exactly
            # what ChEMBL_search_drugs returns (e.g. dolutegravir CHEMBL1213165,
            # parent CHEMBL1229211) -- got a silent empty. On an empty result,
            # resolve the parent and retry once so the search->mechanism chain
            # works instead of falsely reporting "no mechanism on file".
            if (
                tool_name == "ChEMBL_get_drug_mechanisms"
                and isinstance(data, dict)
                and not data.get("mechanisms")
                and mol_id
            ):
                parent_id = self._fetch_parent_chembl_id(mol_id)
                if parent_id:
                    retry_args = dict(arguments)
                    retry_args["drug_chembl_id"] = parent_id
                    retry_params = self._build_params(retry_args)
                    retry_resp = request_with_retry(
                        self.session,
                        "GET",
                        url,
                        params=retry_params,
                        timeout=self.timeout,
                        max_attempts=3,
                        backoff_seconds=0.5,
                    )
                    retry_resp.raise_for_status()
                    retry_data = retry_resp.json()
                    if isinstance(retry_data, dict) and retry_data.get("mechanisms"):
                        response_data["data"] = retry_data
                        response_data["url"] = retry_resp.url
                        response_data["count"] = len(retry_data["mechanisms"])
                        response_data.setdefault("metadata", {})[
                            "resolved_parent_chembl_id"
                        ] = parent_id
                        response_data["metadata"]["note"] = (
                            f"No mechanisms indexed under '{mol_id}' (a salt/child "
                            f"molecule); returned mechanisms for its parent "
                            f"'{parent_id}'."
                        )

            return response_data

        except requests.exceptions.HTTPError as e:
            resp = e.response
            status_code = getattr(resp, "status_code", None)
            detail = None
            if getattr(resp, "text", None):
                # Include a short preview of the response body for debugging,
                # but avoid returning huge payloads.
                detail = resp.text[:500]
            return {
                "status": "error",
                "error": f"ChEMBL API returned HTTP {status_code}",
                "url": getattr(resp, "url", url if "url" in locals() else None),
                "status_code": status_code,
                "detail": detail,
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"ChEMBL API request failed: {str(e)}",
                "url": url if "url" in locals() else None,
                "detail": repr(e),
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "url": url if "url" in locals() else None,
                "detail": repr(e),
            }


@register_tool("ChEMBLTool")
class ChEMBLTool(BaseTool):
    """
    Tool to search for molecules similar to a given compound name or SMILES using the ChEMBL Web Services API.

    Note: This tool is designed for small molecule compounds only. Biologics (antibodies, proteins,
    oligonucleotides, etc.) do not have SMILES structures and cannot be used for structure-based
    similarity search. The tool will provide detailed error messages when biologics are queried,
    explaining the reason and suggesting alternative tools.
    """

    def __init__(self, tool_config, base_url="https://www.ebi.ac.uk/chembl/api/data"):
        super().__init__(tool_config)
        self.base_url = base_url
        self.indigo = Indigo() if HAS_INDIGO else None
        # Match ChEMBLRESTTool: a pooled session and an explicit timeout, so no
        # request can hang indefinitely when the upstream service stops
        # responding rather than returning an error.
        self.session = requests.Session()
        self.timeout = 30

    def run(self, arguments):
        if not HAS_INDIGO:
            return {
                "status": "error",
                "error": f"epam.indigo is required for structure similarity search. "
                f"{install_hint('chem', 'epam.indigo')} The other ChEMBL tools "
                "do not need it.",
            }
        query = arguments.get("query")
        similarity_threshold = arguments.get("similarity_threshold", 80)
        max_results = arguments.get("max_results", 20)

        if not query:
            return {"status": "error", "error": "`query` parameter is required."}
        return self._search_similar_molecules(query, similarity_threshold, max_results)

    def get_chembl_id_by_name(self, compound_name):
        """
        Search ChEMBL for a compound by name and return the ChEMBL ID of the first match.
        """
        headers = {"Accept": "application/json"}
        search_url = f"{self.base_url}/molecule/search.json?q={quote(compound_name)}"
        print(search_url)
        response = request_with_retry(
            self.session,
            "GET",
            search_url,
            headers=headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        results = response.json().get("molecules", [])
        if not results or not isinstance(results, list):
            return {
                "status": "error",
                "error": "No valid results found for the compound name.",
            }
        if not results:
            return {
                "status": "error",
                "error": "No results found for the compound name.",
            }
        top_molecules = results[:3]  # Get the top 3 results
        chembl_ids = [
            molecule.get("molecule_chembl_id")
            for molecule in top_molecules
            if molecule.get("molecule_chembl_id")
        ]
        if not chembl_ids:
            return {
                "status": "error",
                "error": "No ChEMBL IDs found for the compound name.",
            }
        return {"chembl_ids": chembl_ids}

    def get_smiles_pref_name_by_chembl_id(self, query):
        """
        Given a ChEMBL ID, return a dict with canonical SMILES and preferred name.
        """
        headers = {"Accept": "application/json"}
        if query.upper().startswith("CHEMBL"):
            molecule_url = f"{self.base_url}/molecule/{quote(query)}.json"
            response = request_with_retry(
                self.session,
                "GET",
                molecule_url,
                headers=headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            molecule = response.json()
            if not molecule or not isinstance(molecule, dict):
                return {
                    "status": "error",
                    "error": "No valid molecule found for the given ChEMBL ID.",
                }
            molecule_structures = molecule.get("molecule_structures")
            if not molecule_structures or not isinstance(molecule_structures, dict):
                return {
                    "status": "error",
                    "error": "Molecule structures not found or invalid for the ChEMBL ID.",
                }
            smiles = molecule_structures.get("canonical_smiles")
            pref_name = molecule.get("pref_name")
            if not smiles:
                return {
                    "status": "error",
                    "error": "SMILES not found for the given ChEMBL ID.",
                }
            return {"smiles": smiles, "pref_name": pref_name}
        else:
            return None

    def get_chembl_smiles_pref_name_id_by_name(self, compound_name):
        """
        Search ChEMBL for a compound by name and return a list of dicts with ChEMBL ID, canonical SMILES, and preferred name for the top 5 matches.
        """
        headers = {"Accept": "application/json"}
        search_url = f"{self.base_url}/molecule/search.json?q={quote(compound_name)}"
        response = request_with_retry(
            self.session,
            "GET",
            search_url,
            headers=headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        results = response.json().get("molecules", [])
        if not results or not isinstance(results, list):
            return {
                "status": "error",
                "error": "No valid results found for the compound name.",
            }
        top_molecules = results[:5]
        output = []
        molecules_without_smiles = []
        for molecule in top_molecules:
            chembl_id = molecule.get("molecule_chembl_id", None)
            molecule_structures = molecule.get("molecule_structures", {})
            molecule_type = molecule.get("molecule_type", "Unknown")
            if molecule_structures is not None:
                smiles = molecule_structures.get("canonical_smiles", None)
            else:
                smiles = None
            pref_name = molecule.get("pref_name")
            if chembl_id and smiles:
                output.append(
                    {"chembl_id": chembl_id, "smiles": smiles, "pref_name": pref_name}
                )
            elif chembl_id and not smiles:
                smiles_pre_name_dict = self.get_smiles_pref_name_by_chembl_id(chembl_id)
                if (
                    isinstance(smiles_pre_name_dict, dict)
                    and "error" not in smiles_pre_name_dict
                ):
                    output.append(
                        {
                            "chembl_id": chembl_id,
                            "smiles": smiles_pre_name_dict["smiles"],
                            "pref_name": smiles_pre_name_dict.get("pref_name"),
                        }
                    )
                else:
                    # Store info about molecules found but without SMILES
                    molecules_without_smiles.append(
                        {
                            "chembl_id": chembl_id,
                            "pref_name": pref_name,
                            "molecule_type": molecule_type,
                        }
                    )
        if not output:
            # Provide detailed error message with reason and alternative tools
            error_msg = "No ChEMBL IDs or SMILES found for the compound name."
            if molecules_without_smiles:
                molecule_types = set(
                    [
                        m.get("molecule_type")
                        for m in molecules_without_smiles
                        if m.get("molecule_type")
                    ]
                )
                if any(
                    mt in ["Antibody", "Protein", "Oligonucleotide", "Oligosaccharide"]
                    for mt in molecule_types
                ):
                    error_msg = (
                        f"The compound '{compound_name}' was found in ChEMBL but does not have a SMILES structure. "
                        f"This tool is designed for small molecule compounds only. "
                        f"The found molecule(s) are of type(s): {', '.join(molecule_types)}. "
                        f"Biologics (antibodies, proteins, etc.) do not have SMILES representations. "
                        f"For searching similar biologics, consider using: "
                        f"PDB_search_similar_structures (for structure/sequence similarity search using PDB ID or sequence), "
                        f"BLAST_protein_search (for protein/antibody sequence similarity search, requires amino acid sequence), "
                        f"or UniProt_search (for searching proteins in UniProt database). "
                        f"For small molecule similarity search, use: PubChem_search_compounds_by_similarity (requires SMILES input)."
                    )
                else:
                    error_msg = (
                        f"The compound '{compound_name}' was found in ChEMBL (ChEMBL ID(s): "
                        f"{', '.join([m.get('chembl_id') for m in molecules_without_smiles[:3]])}) "
                        f"but does not have a SMILES structure available. "
                        f"This tool requires SMILES for similarity search. "
                        f"For searching similar small molecules, consider using: "
                        f"PubChem_search_compounds_by_similarity (requires SMILES input)."
                    )
            return {"status": "error", "error": error_msg}
        return output

    def _search_similar_molecules(self, query, similarity_threshold, max_results):
        headers = {"Accept": "application/json"}

        smiles_info_list = []

        # If the query looks like a ChEMBL ID, fetch its SMILES and pref_name
        if isinstance(query, str) and query.upper().startswith("CHEMBL"):
            result = self.get_smiles_pref_name_by_chembl_id(query)
            if isinstance(result, dict) and "error" in result:
                return result
            smiles_info_list.append(
                {
                    "chembl_id": query,
                    "smiles": result["smiles"],
                    "pref_name": result.get("pref_name"),
                }
            )

        # If not a ChEMBL ID, check if it's a SMILES string (contains structural chars)
        _smiles_chars = set("=()[]@#+\\/%")
        if (
            len(smiles_info_list) == 0
            and isinstance(query, str)
            and any(c in query for c in _smiles_chars)
        ):
            smiles_info_list.append(
                {"chembl_id": None, "smiles": query, "pref_name": None}
            )

        # Otherwise use get_chembl_smiles_pref_name_id_by_name to get info
        if len(smiles_info_list) == 0 and isinstance(query, str):
            results = self.get_chembl_smiles_pref_name_id_by_name(query)
            if isinstance(results, dict) and "error" in results:
                return results
            for item in results:
                smiles_info_list.append(item)

        if len(smiles_info_list) == 0:
            # Check if the compound exists in ChEMBL but without SMILES
            if isinstance(query, str) and not query.upper().startswith("CHEMBL"):
                # Try to get molecule info to provide better error message
                headers = {"Accept": "application/json"}
                search_url = f"{self.base_url}/molecule/search.json?q={quote(query)}"
                try:
                    response = request_with_retry(
                        self.session,
                        "GET",
                        search_url,
                        headers=headers,
                        timeout=self.timeout,
                    )
                    response.raise_for_status()
                    results = response.json().get("molecules", [])
                    # The search also returns molecules that only mention the text.
                    molecule = next(
                        (
                            m
                            for m in results
                            if str(m.get("pref_name")).casefold() == query.casefold()
                        ),
                        None,
                    )
                    if molecule:
                        molecule_type = molecule.get("molecule_type", "Unknown")
                        chembl_id = molecule.get("molecule_chembl_id")
                        if molecule_type in [
                            "Antibody",
                            "Protein",
                            "Oligonucleotide",
                            "Oligosaccharide",
                        ]:
                            return {
                                "status": "error",
                                "error": (
                                    f"The compound '{query}' was found in ChEMBL (ChEMBL ID: {chembl_id}) "
                                    f"but is a {molecule_type.lower()}, not a small molecule. "
                                    f"This tool is designed for small molecule compounds only. "
                                    f"Biologics (antibodies, proteins, etc.) do not have SMILES representations "
                                    f"and cannot be used for structure-based similarity search. "
                                    f"For searching similar biologics, consider using: "
                                    f"PDB_search_similar_structures (for structure/sequence similarity search using PDB ID or sequence), "
                                    f"BLAST_protein_search (for protein/antibody sequence similarity search, requires amino acid sequence), "
                                    f"or UniProt_search (for searching proteins in UniProt database). "
                                    f"For small molecule similarity search, use: PubChem_search_compounds_by_similarity (requires SMILES input)."
                                ),
                            }
                except Exception:
                    pass
            return {
                "status": "error",
                "error": (
                    f"SMILES representation not found for the compound '{query}'. "
                    f"This tool requires SMILES structure for similarity search. "
                    f"If you have a SMILES string, you can use it directly as the query. "
                    f"Alternatively, consider using PubChem_search_compounds_by_similarity "
                    f"(requires SMILES input) for similarity search."
                ),
            }

        results_list = []
        for info in smiles_info_list:
            smiles = info["smiles"]
            pref_name = info.get("pref_name")
            chembl_id = info.get("chembl_id")
            mol = self.indigo.loadMolecule(smiles)
            if mol is None:
                return {
                    "status": "error",
                    "error": "Failed to load molecule with Indigo.",
                }

            encoded_smiles = quote(smiles)
            similarity_url = f"{self.base_url}/similarity/{encoded_smiles}/{similarity_threshold}.json?limit={max_results}"
            sim_response = request_with_retry(
                self.session,
                "GET",
                similarity_url,
                headers=headers,
                timeout=self.timeout,
            )
            sim_response.raise_for_status()
            sim_results = sim_response.json().get("molecules", [])
            similar_molecules = []
            for mol in sim_results:
                sim_chembl_id = mol.get("molecule_chembl_id")
                sim_pref_name = mol.get("pref_name", "N/A")
                mol_structures = mol.get("molecule_structures", {})
                if mol_structures is None:
                    continue
                mol_smiles = mol_structures.get("canonical_smiles", "N/A")
                similarity = mol.get("similarity", "N/A")
                similar_molecules.append(
                    {
                        "chembl_id": sim_chembl_id,
                        "pref_name": sim_pref_name,
                        "smiles": mol_smiles,
                        "similarity": similarity,
                    }
                )
            if len(similar_molecules) == 0:
                continue
            results_list.append(
                {
                    "chembl_id": chembl_id,
                    "pref_name": pref_name,
                    "smiles": smiles,
                    "similar_molecules": similar_molecules,
                }
            )

        return results_list
