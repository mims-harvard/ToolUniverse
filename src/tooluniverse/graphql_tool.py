from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .http_utils import split_timeout
from .tool_registry import register_tool
import logging
import re
import requests
import copy
import time

logger = logging.getLogger(__name__)

# Upper bound on how long DiseaseTargetScoreTool will paginate through
# OpenTargets associatedTargets before returning what it has so far. A
# disease can have >10,000 associated targets; without a bound the loop
# issues hundreds of sequential requests and can run for many minutes.
_DISEASE_TARGET_SCORE_TIME_BUDGET_S = 25.0

# OpenTargets rejects a baselineExpression page size above 3000 with a
# "pagination error" (probed live against the v4 API: size=3000 succeeds,
# size=5000 returns "the size must be between 0 and 3000"). Clamp rather than
# let a caller's optimistic size turn into an opaque API failure.
_OT_EXPRESSION_MAX_PAGE_SIZE = 3000

# Page size Open Targets applies when a query passes no `page`/`size` argument.
# Nothing in this repo sets it: the tool configs declare no default page size
# and GraphQLTool.run only injects a default for a flat `size` parameter, so a
# `page: Pagination` variable simply arrives null. Probed live against the v4
# API for drug(chemblId: "CHEMBL521").adverseEvents -- `page` omitted and
# `page: null` both return 25 rows beside `count: 55`, while
# `page: {index: 0, size: 60}` returns all 55.
_OT_DEFAULT_PAGE_SIZE = 25

# The 3000-row page ceiling is API-wide, not specific to baselineExpression:
# probed live, target(ensemblId: "ENSG00000141510").interactions with
# `page: {index: 0, size: 8626}` fails with "There was a pagination error. You
# used size 8626 but the size must be between 0 and 3000", while size 3000
# succeeds. A "re-query with size=<total>" hint must therefore be clamped, or
# it would hand the caller an argument the API rejects.
_OT_MAX_PAGE_SIZE = _OT_EXPRESSION_MAX_PAGE_SIZE


def validate_query(query_str, schema_str):
    # Imported here because this function is the only user of graphql-core, and
    # the tools that send GraphQL queries never call it.
    from graphql import build_schema
    from graphql.language import parse
    from graphql.validation import validate

    try:
        # Build the GraphQL schema object from the provided schema string
        schema = build_schema(schema_str)

        # Parse the query string into an AST (Abstract Syntax Tree)
        query_ast = parse(query_str)

        # Validate the query AST against the schema
        validation_errors = validate(schema, query_ast)

        if not validation_errors:
            return True
        else:
            # Collect and return the validation errors
            error_messages = "\n".join(str(error) for error in validation_errors)
            return f"Query validation errors:\n{error_messages}"
    except Exception as e:
        return f"An error occurred during validation: {str(e)}"


def remove_none_and_empty_values(json_obj):
    """Remove all key-value pairs where the value is None or an empty list"""
    if isinstance(json_obj, dict):
        return {
            k: remove_none_and_empty_values(v)
            for k, v in json_obj.items()
            if v is not None and v != []
        }
    elif isinstance(json_obj, list):
        # Filter on the *recursed* item, not the original: a list entry
        # like {"disease": None} isn't empty pre-recursion, but stripping
        # its null "disease" key turns it into {} -- confirmed live in
        # OpenTargets_get_associated_drugs_by_target_ensemblID's "diseases"
        # list, which was leaving bare {} placeholders interleaved with
        # real entries instead of dropping them like every other null.
        cleaned = [
            remove_none_and_empty_values(item)
            for item in json_obj
            if item is not None and item != []
        ]
        return [item for item in cleaned if item != {}]
    else:
        return json_obj


def _fields_without_data(data):
    """Paths of the entity's own fields that came back null or empty.

    Read before remove_none_and_empty_values() takes them out. Only the fields
    of each top-level entity: they are what the caller asked about.
    """
    if not isinstance(data, dict):
        return []
    return [
        f"{entity}.{field}"
        for entity, fields in data.items()
        if isinstance(fields, dict)
        for field, value in fields.items()
        if value is None or value == []
    ]


def execute_query(endpoint_url, query, variables=None):
    response = requests.post(
        endpoint_url,
        json={"query": query, "variables": variables},
        timeout=split_timeout(30),
    )
    try:
        if not response.ok:
            print(f"HTTP {response.status_code} from API: {response.text[:200]}")
            return None
        result = response.json()
        without_data = (
            _fields_without_data(result.get("data")) if isinstance(result, dict) else []
        )
        result = remove_none_and_empty_values(result)
        # Check if the response contains errors
        if "errors" in result:
            # Log only the human-readable `message` of each GraphQL error, not
            # the raw error objects: some APIs (e.g. OpenNeuro) include an
            # `extensions.stacktrace` with internal server file paths, which
            # was previously printed to stdout verbatim -- visible in every
            # caller's output (CLI, MCP client) as an internal-implementation
            # leak, not a useful diagnostic. `logger.debug` also keeps this out
            # of default-level output entirely.
            messages = [
                e.get("message", str(e)) if isinstance(e, dict) else str(e)
                for e in result["errors"]
            ]
            logger.debug("GraphQL query returned errors: %s", "; ".join(messages))
            return None
        # Feature-94A-002: always return result when data key is present,
        # even if all values are empty/null (e.g. disease not found = {"data": {}}).
        # Callers distinguish empty results from errors via status envelope.
        elif "data" not in result:
            logger.debug("GraphQL response had no 'data' key")
            return None
        else:
            if without_data:
                result["fields_without_data"] = without_data
            return result
    except requests.exceptions.JSONDecodeError:
        logger.debug("Could not decode GraphQL response as JSON")
        return None


class GraphQLTool(BaseTool):
    def __init__(self, tool_config, endpoint_url):
        super().__init__(tool_config)
        self.endpoint_url = endpoint_url
        self.query_schema = tool_config["query_schema"]
        self.parameters = tool_config["parameter"]["properties"]
        self.default_size = 5

    def _empty_result_error(self, arguments):
        """Message when a query resolves but every top-level field is null/empty.

        Subclasses override this to give API-specific guidance (e.g. an
        EFO->MONDO hint for OpenTargets). The default names the arguments so the
        caller can see which identifier failed to resolve.
        """
        return (
            "The query returned no matching record — the requested entity was not "
            f"found. Verify the identifier(s) are current and correct: {arguments}."
        )

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)
        if "size" in self.parameters and "size" not in arguments:
            # Honor the size parameter's own schema default when it declares one
            # (e.g. a targets-by-disease tool that pages 50 at a time); fall back
            # to the generic default only when the tool declares no size default.
            # Otherwise this hardcoded 5 silently overrode a tool's intended
            # larger default, capping results far below what the query allows.
            size_default = self.parameters["size"].get("default", self.default_size)
            arguments["size"] = size_default
        result = execute_query(
            endpoint_url=self.endpoint_url, query=self.query_schema, variables=arguments
        )
        if result is None:
            return {"status": "error", "error": "No data returned from API"}
        data = result.get("data", result)
        without_data = result.get("fields_without_data")
        # remove_none_and_empty_values() strips a null/empty top-level entity, so
        # data == {} means the requested record was not found. Report that
        # explicitly rather than as a misleading empty success. A genuine empty
        # *result set* (e.g. a 0-hit search) keeps its container key
        # ({"search": {}}) and is therefore not caught here.
        if not data:
            return {"status": "error", "error": self._empty_result_error(arguments)}
        result = {"status": "success", "data": data}
        # The stripping above also removes a field that has nothing recorded, and
        # an answer without the one field the tool is for (PCSK9's safety
        # liabilities) reads as a broken tool, not as "none known".
        if without_data and "hits" not in self.query_schema:
            result["metadata"] = {
                "fields_without_data": without_data,
                "fields_without_data_note": (
                    "The source was asked for these fields and returned nothing, so "
                    "they are left out of data: none is recorded for this entry, or "
                    "none passes a threshold, filter or page given in the call."
                ),
            }
        # Fix Round 17: for a search(...)-shaped query, the same stripping
        # collapses a genuine 0-hit result down to an opaque empty container
        # ({"search": {}}) once its "hits": [] list is removed -- indistinguishable
        # from a malformed/broken response without reading this source file.
        # Confirmed live: OpenTargets_get_disease_ids_by_name with
        # "high-risk prostate cancer" returns status=success, data={"search": {}},
        # with no indication that this means zero matches. Only fires for queries
        # that actually declare a "hits" field, so entity-lookup tools (which
        # legitimately return smaller nested objects) are unaffected.
        if "hits" in self.query_schema:
            empty_key = next((k for k, v in data.items() if v == {}), None)
            if empty_key:
                result.setdefault("metadata", {})["note"] = (
                    f"0 matches found (empty '{empty_key}' result). This is a "
                    "genuine zero-hit search, not an error -- try a shorter or "
                    "simpler phrasing of the search term."
                )
        return result


# Open Targets datasource IDs that were renamed upstream. The retired name is
# not aliased server-side -- it simply matches nothing -- so queries using it
# come back as a successful zero-row result.
_OT_RENAMED_DATASOURCES = {
    "ot_genetics_portal": "gwas_credible_sets",
    "chembl": "clinical_precedence",
}


def _ot_more_rows_hint(parameters, count):
    """Name the exact argument that fetches the rows Open Targets withheld.

    Open Targets tools expose pagination three different ways -- a `page`
    object, a flat `size` (sometimes with `index`), or nothing at all -- so the
    hint is derived from the tool's own declared parameters instead of assumed.
    A truncation flag that says "there is more" without saying how to get it is
    only half a disclosure.
    """
    size = min(count, _OT_MAX_PAGE_SIZE)
    page = parameters.get("page")
    if isinstance(page, dict) and "size" in (page.get("properties") or {}):
        hint = f'Re-query with page: {{"index": 0, "size": {size}}}'
    elif "size" in parameters:
        index = " and index: 0" if "index" in parameters else ""
        hint = f"Re-query with size: {size}{index}"
    else:
        return (
            "This tool exposes no pagination parameter, so the withheld rows "
            "cannot be retrieved through it -- narrow the query instead."
        )
    if size < count:
        return (
            f"{hint} to get the first {size} rows (Open Targets rejects a page "
            f"size above {_OT_MAX_PAGE_SIZE}), then step the page index to "
            "reach the rest."
        )
    return f"{hint} to get every row."


def _ot_disclose_row_truncation(node, field=None, findings=None):
    """Annotate every ``count`` + ``rows`` container with returned/truncated.

    Open Targets reports a collection as ``{count, rows}`` where ``count`` is
    the size of the whole collection and ``rows`` is one page of it. Nothing in
    the payload says so, so ``count: 55`` sits directly beside 25 rows and reads
    as "the number of rows you were given" (or makes the 25 rows look complete).

    Purely additive: ``returned`` and ``truncated`` are new keys placed beside
    the untouched ``count`` and ``rows``. Containers that already carry a
    ``truncated`` key keep theirs (baselineExpression computes a page-index
    aware one), and payloads with no ``count``/``rows`` pair -- e.g. a
    ``mechanismsOfAction { rows }`` block, which reports no total -- are left
    alone, since truncation is not detectable there.

    Returns the ``(field, returned, count)`` triples that came up short.
    """
    if findings is None:
        findings = []
    if isinstance(node, dict):
        rows = node.get("rows")
        count = node.get("count")
        if (
            isinstance(rows, list)
            and isinstance(count, int)
            and not isinstance(count, bool)
            and "truncated" not in node
        ):
            returned = len(rows)
            node["returned"] = returned
            node["truncated"] = returned < count
            if returned < count:
                findings.append((field or "rows", returned, count))
        for key, value in node.items():
            if key in ("returned", "truncated"):
                continue
            _ot_disclose_row_truncation(value, key, findings)
    elif isinstance(node, list):
        for item in node:
            _ot_disclose_row_truncation(item, field, findings)
    return findings


_OT_NAME_QUERY = """
query otName($q: String!, $entity: [String!]!, $size: Int!) {
  search(queryString: $q, entityNames: $entity, page: {index: 0, size: $size}) {
    hits {
      id
      name
      object {
        ... on Drug {
          synonyms { label }
          tradeNames { label }
          crossReferences { ids }
        }
        ... on Target {
          approvedName
          synonyms { label }
          proteinIds { id }
        }
        ... on Disease {
          diseaseSynonyms: synonyms { relation terms }
        }
      }
    }
  }
}
"""


def _ot_hits(endpoint_url: str, name: str, entity: str, size: int) -> list:
    """Open Targets' search hits for a name; raises when it did not answer."""
    result = execute_query(
        endpoint_url, _OT_NAME_QUERY, {"q": name, "entity": [entity], "size": size}
    )
    if result is None:
        raise requests.exceptions.RequestException(
            f"Open Targets did not answer the search for '{name}'"
        )
    return ((result.get("data") or {}).get("search") or {}).get("hits") or []


def _ot_labels(hit: dict, *keys: str) -> list:
    record = hit.get("object") or {}
    return [row.get("label") for key in keys for row in record.get(key) or []]


def _ot_drugs_named(endpoint_url: str, name: str) -> list:
    """(id, name) of the drugs that carry exactly this name or accession.

    The search also returns drugs that only mention the text: "EGFR inhibitor"
    gives aumolertinib first.
    """
    wanted = name.casefold()
    found = []
    for hit in _ot_hits(endpoint_url, name, "drug", 5):
        names = [hit.get("name"), *_ot_labels(hit, "synonyms", "tradeNames")]
        for row in (hit.get("object") or {}).get("crossReferences") or []:
            names += row.get("ids") or []
        if wanted in {str(n).casefold() for n in names if n}:
            found.append((hit["id"], hit.get("name")))
    return found


def _ot_disease_terms(hit: dict, exact: bool) -> list:
    return [
        term
        for row in (hit.get("object") or {}).get("diseaseSynonyms") or []
        if (row.get("relation") == "hasExactSynonym") is exact
        for term in row.get("terms") or []
    ]


# The kinds of name each entity has, its own first.
_OT_NAMES = {
    "target": (
        lambda h: [h["id"], h.get("name")],
        lambda h: [(h.get("object") or {}).get("approvedName")],
        lambda h: (
            _ot_labels(h, "synonyms")
            + [r.get("id") for r in (h.get("object") or {}).get("proteinIds") or []]
        ),
    ),
    "disease": (
        lambda h: [h["id"], h.get("name")],
        lambda h: _ot_disease_terms(h, exact=True),
        lambda h: _ot_disease_terms(h, exact=False),
    ),
}


def _ot_the_one_named(endpoint_url: str, name: str, entity: str, key: str) -> tuple:
    """(id, name) of the one gene or disease called ``name``.

    The first search hit is not it: "CD3" gives CD38 and "p38", a synonym of eight
    genes, gives MAPK1. Raises ``NotOneRecord`` naming the candidates.
    """
    hit, _ = the_one_named(
        name,
        _ot_hits(endpoint_url, name, entity, 25),
        _OT_NAMES[entity],
        id_of=lambda h: h["id"],
        describe=lambda h: f"{h.get('name')} ({h['id']})",
        what=f"Open Targets {entity}s",
        pass_instead=f"Pass the {key} of the one you mean.",
    )
    return hit["id"], hit.get("name")


_CHEMBL_ID = re.compile(r"CHEMBL\d+", re.IGNORECASE)
_ENSEMBL_ID = re.compile(r"ENS[A-Z]*G\d+(\.\d+)?", re.IGNORECASE)


def _ot_entity_not_found_message(arguments):
    """Build a helpful error when an OpenTargets ID does not resolve.

    OpenTargets migrated most disease IDs from EFO to MONDO, so many legacy
    EFO disease IDs (e.g. EFO_0000305 breast carcinoma) now resolve to null
    and the API returns an empty entity. Surface that explicitly instead of a
    misleading empty success (issue #264).
    """
    disease_id = arguments.get("efoId") or arguments.get("entityId")
    if isinstance(arguments.get("diseaseIds"), list) and arguments["diseaseIds"]:
        disease_id = arguments["diseaseIds"][0]
    if disease_id is not None:
        return (
            f"OpenTargets returned no disease for ID '{disease_id}'. OpenTargets "
            "migrated most disease IDs from EFO to MONDO, so many legacy EFO "
            "disease IDs now resolve to null. Pass a current MONDO ID (e.g. "
            "MONDO_0005011 for Crohn disease); look up a disease's current ID by "
            "name with OpenTargets_multi_entity_search_by_query_string."
        )
    ensembl_id = arguments.get("ensemblId")
    if ensembl_id is not None:
        return (
            f"OpenTargets returned no target for Ensembl ID '{ensembl_id}'. "
            "Verify the ID (e.g. ENSG00000141510 for TP53) or pass gene_symbol "
            "to auto-resolve it."
        )
    variant_id = arguments.get("variantId")
    if variant_id is not None:
        return (
            f"OpenTargets returned no variant for ID '{variant_id}'. Use the "
            "chr_pos_ref_alt format with UNDERSCORES (e.g. '19_44908684_T_C'); "
            "the hyphen form gnomAD emits ('19-44908684-T-C') is auto-converted, "
            "so a remaining failure means the variant is genuinely absent from "
            "OpenTargets. rsIDs are not accepted here."
        )
    chembl_id = arguments.get("chemblId")
    if chembl_id is not None:
        return (
            f"OpenTargets returned no drug for '{chembl_id}'. Pass the drug's "
            "ChEMBL ID (e.g. CHEMBL941 for imatinib); look it up by name with "
            "OpenTargets_get_drug_chembId_by_generic_name."
        )
    return (
        "OpenTargets returned no entity for the provided identifier(s). Verify "
        "the ID is current — OpenTargets periodically remaps disease IDs from "
        "EFO to MONDO."
    )


@register_tool("OpenTarget")
class OpentargetTool(GraphQLTool):
    def __init__(self, tool_config):
        self.endpoint_url = "https://api.platform.opentargets.org/api/v4/graphql"
        super().__init__(tool_config, self.endpoint_url)

    @staticmethod
    def _normalize_variant_id(value):
        """Accept gnomAD's hyphen-delimited variant id and convert it to the
        underscore form OpenTargets requires. gnomad_search_variants /
        gnomad_get_variant_populations emit 'chr-pos-ref-alt' (e.g.
        '19-44908684-T-C'), but OpenTargets' variant(variantId:) wants
        'chr_pos_ref_alt' -- feeding the hyphen form straight through returned a
        misleading "no entity ... EFO to MONDO" error, a cross-tool chaining
        break. Only rewrite when the value is exactly chr-pos-ref-alt (4
        hyphen-separated parts, no underscores); leave everything else untouched.
        """
        if not isinstance(value, str) or "_" in value or "-" not in value:
            return value
        parts = value.split("-")
        if len(parts) == 4 and all(parts):
            return "_".join(parts)
        return value

    @staticmethod
    def _normalize_ot_disease_id(value):
        """Convert a colon ontology CURIE to the underscore form OpenTargets
        uses. OpenTargets keys diseases/phenotypes as 'MONDO_0010315' /
        'EFO_0005555' / 'OMIM_300400', but every other tool (HPO, Monarch,
        OpenTargets' OWN cross-reference output) emits the canonical colon form
        'MONDO:0010315'. Feeding the colon form to OpenTargets_map_any_disease_id
        returned a silent empty (just the echoed term, no cross-refs) -- even the
        tool's documented 'OMIM:604302' example was broken. Rewrite an exact
        PREFIX:suffix CURIE; leave Ensembl/ChEMBL ids and everything else alone."""
        if not isinstance(value, str) or ":" not in value:
            return value
        m = re.match(r"^([A-Za-z]+):([A-Za-z0-9]+)$", value.strip())
        return f"{m.group(1)}_{m.group(2)}" if m else value

    def _empty_result_error(self, arguments):
        return _ot_entity_not_found_message(arguments)

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)

        # Accept gnomAD's hyphen-delimited variant id (chr-pos-ref-alt) and
        # convert it to the underscore form OpenTargets requires -- must run
        # BEFORE the query and before the hyphen->space retry below (which is
        # for hyphenated NAMES, not coordinate ids).
        if arguments.get("variantId"):
            arguments["variantId"] = self._normalize_variant_id(arguments["variantId"])

        # Accept the canonical colon CURIE ('MONDO:0010315') that HPO/Monarch and
        # OpenTargets' own xref output emit, converting to the underscore form
        # OpenTargets keys on -- otherwise the colon form silently returns empty.
        for _id_key in ("inputId", "efoId", "entityId"):
            if arguments.get(_id_key):
                arguments[_id_key] = self._normalize_ot_disease_id(arguments[_id_key])
        if isinstance(arguments.get("diseaseIds"), list):
            arguments["diseaseIds"] = [
                self._normalize_ot_disease_id(v) for v in arguments["diseaseIds"]
            ]

        # Bridge efoId -> diseaseIds for tools whose query takes the diseaseIds
        # ARRAY (e.g. search_gwas_studies_by_disease). Every OTHER OpenTargets
        # disease tool uses `efoId`, so a user naturally reuses it here -- but the
        # unrecognized efoId was silently ignored and the tool returned a
        # plausible "0 studies" success (Parkinson's MONDO_0005180: efoId -> 0,
        # diseaseIds -> 103).
        if (
            "diseaseIds" in self.query_schema
            and not arguments.get("diseaseIds")
            and arguments.get("efoId")
        ):
            arguments["diseaseIds"] = [arguments.pop("efoId")]

        # Strip a versioned Ensembl id suffix ('ENSG00000120659.16') that
        # UniProt_id_mapping emits -- OpenTargets rejects it ("no target for
        # Ensembl ID ...") and only accepts the unversioned form.
        _ens = arguments.get("ensemblId")
        if isinstance(_ens, str):
            arguments["ensemblId"] = re.sub(r"^(ENSG\d+)\.\d+$", r"\1", _ens)

        # A name in an identifier parameter ("imatinib", "PCSK9") can only mean
        # the entity of that name; look it up rather than answer "no entity".
        resolved_names = []
        _drug = arguments.get("chemblId")
        if isinstance(_drug, str) and _drug and not _CHEMBL_ID.fullmatch(_drug.strip()):
            try:
                _found = _ot_drugs_named(self.endpoint_url, _drug.strip())
            except requests.exceptions.RequestException as error:
                return {"status": "error", "error": f"{error}; retry later."}
            if _found:
                arguments["chemblId"] = _found[0][0]
                _note = f"chemblId '{_drug}' -> {_found[0][0]} ({_found[0][1]})"
                if _found[1:]:
                    _note += ", also a name of " + ", ".join(
                        f"{i} ({n})" for i, n in _found[1:]
                    )
                resolved_names.append(_note)
        _gene = arguments.get("ensemblId")
        if (
            isinstance(_gene, str)
            and _gene
            and not _ENSEMBL_ID.fullmatch(_gene.strip())
        ):
            arguments["gene_symbol"] = arguments.pop("ensemblId")

        # Normalize common aliases before resolution
        if "ensemblId" not in arguments and "gene_symbol" not in arguments:
            for alias in ("target", "gene", "gene_name"):
                if arguments.get(alias):
                    arguments["gene_symbol"] = arguments.pop(alias)
                    break
        if "efoId" not in arguments and "disease_name" not in arguments:
            for alias in ("disease", "disease_id", "trait"):
                if arguments.get(alias):
                    arguments["disease_name"] = arguments.pop(alias)
                    break

        # Resolve gene_symbol → ensemblId and disease_name → efoId (or diseaseIds)
        # when the identifier itself was not given.
        lookups = []
        if "ensemblId" not in arguments and "gene_symbol" in arguments:
            lookups.append(("gene_symbol", "target", "ensemblId"))
        if (
            "efoId" not in arguments
            and "diseaseIds" not in arguments
            and "disease_name" in arguments
        ):
            _key = "diseaseIds" if "diseaseIds" in self.query_schema else "efoId"
            lookups.append(("disease_name", "disease", _key))
        for _given_as, _entity, _key in lookups:
            _name = str(arguments.pop(_given_as)).strip()
            if _entity == "disease":
                _name = self._normalize_ot_disease_id(_name)
            elif _ENSEMBL_ID.fullmatch(_name):
                _name = _name.split(".")[0]
            try:
                _id, _label = _ot_the_one_named(self.endpoint_url, _name, _entity, _key)
            except NotOneRecord as error:
                return {"status": "error", "error": str(error)}
            except requests.exceptions.RequestException as error:
                return {
                    "status": "error",
                    "error": f"{error}. This is not a 'not found'; retry later.",
                }
            arguments[_key] = [_id] if _key == "diseaseIds" else _id
            if _name.casefold() not in (_id.casefold(), str(_label).casefold()):
                resolved_names.append(f"{_given_as} '{_name}' -> {_id} ({_label})")

        # Open Targets retires datasource IDs without keeping the old name as an
        # alias, so a stale ID returns a perfectly successful "count: 0" that is
        # indistinguishable from "this datasource has no evidence for this pair"
        # (confirmed live: IL23R/Crohn disease returns 0 rows for
        # 'ot_genetics_portal' and 43 for 'gwas_credible_sets'; TP53/cancer
        # returns 0 and 51). Remap the retired IDs and say so, rather than
        # letting the caller conclude the evidence does not exist.
        renamed_datasources = []
        _ds = arguments.get("datasourceIds")
        if isinstance(_ds, list):
            remapped = []
            for _id in _ds:
                _new = _OT_RENAMED_DATASOURCES.get(_id)
                if _new:
                    renamed_datasources.append(f"'{_id}' -> '{_new}'")
                    remapped.append(_new)
                else:
                    remapped.append(_id)
            arguments = dict(arguments, datasourceIds=remapped)

        # OpenTargets_get_target_expression_by_ensemblID paginates
        # baselineExpression. Pin the effective page here (clamped to what the
        # API accepts) so the post-processing below can report "N of COUNT"
        # instead of leaving the caller to compare `count` against len(rows).
        _is_expression_tool = (
            self.tool_config.get("name")
            == "OpenTargets_get_target_expression_by_ensemblID"
        )
        if _is_expression_tool:
            _size = arguments.get("size")
            if not isinstance(_size, int) or isinstance(_size, bool) or _size < 1:
                _size = self.parameters.get("size", {}).get("default", 250)
            arguments["size"] = min(int(_size), _OT_EXPRESSION_MAX_PAGE_SIZE)
            _index = arguments.get("index")
            if not isinstance(_index, int) or isinstance(_index, bool) or _index < 0:
                _index = 0
            arguments["index"] = int(_index)

        result = super().run(arguments)

        if resolved_names and result.get("status") == "success":
            result.setdefault("metadata", {})["name_lookup_note"] = (
                "Looked up by name in Open Targets: " + "; ".join(resolved_names)
            )

        if renamed_datasources and result.get("status") == "success":
            result.setdefault("metadata", {})["datasource_rename_note"] = (
                "Retired Open Targets datasource ID(s) remapped: "
                + "; ".join(renamed_datasources)
                + ". Use the current name(s) directly to avoid this remapping."
            )

        # Make baselineExpression truncation explicit. The API's default page
        # size is 25 and the query previously passed no `page` argument at all,
        # so a target with 1409 rows returned 25 of them with `count: 1409` as
        # the only (easily missed) hint -- e.g. for NLRP7 (ENSG00000167634) the
        # 25 delivered rows held exactly one GTEx tissue and omitted testis,
        # its highest-expressing GTEx tissue. Report returned/truncated/page
        # so a caller can tell "250 of 1409" from "1409 of 1409" directly.
        if _is_expression_tool and result.get("status") == "success":
            _target = result.get("data", {}).get("target") or {}
            _expr = _target.get("baselineExpression")
            if isinstance(_expr, dict):
                _rows = _expr.get("rows")
                _returned = len(_rows) if isinstance(_rows, list) else 0
                _count = _expr.get("count")
                _index = arguments.get("index", 0)
                _size = arguments.get("size", 250)
                _expr["returned"] = _returned
                _expr["page"] = {"index": _index, "size": _size}
                _fetched_through = _index * _size + _returned
                _truncated = isinstance(_count, int) and _fetched_through < _count
                _expr["truncated"] = _truncated
                if _truncated:
                    result.setdefault("metadata", {})["note"] = (
                        f"PARTIAL RESULT: {_returned} of {_count} baseline "
                        f"expression rows returned (page index={_index}, "
                        f"size={_size}). Rows from any one datasource (e.g. "
                        "gtex) are interleaved across the full result, so this "
                        "page is not a complete view of any single source. "
                        f"Re-query with size={_OT_EXPRESSION_MAX_PAGE_SIZE} to "
                        "get every row, or advance `index` to page through."
                    )

        # Add note when IntOGen evidence count is 0 (Feature-122B-002).
        # Fix-R31D-3: this note is IntOGen-specific but was applied to every
        # tool built on this shared base class whenever evidences.count == 0
        # -- confirmed live it fired for OpenTargets_get_evidence_by_datasource
        # queried with datasourceIds=["chembl"], blaming IntOGen (never
        # queried at all) for a zero count and even telling the caller to
        # "use OpenTargets_get_evidence_by_datasource instead" while that IS
        # the tool being called. Gate it to the actual IntOGen-only tool.
        if (
            result.get("status") == "success"
            and self.tool_config.get("name") == "OpenTargets_target_disease_evidence"
        ):
            evidences = result.get("data", {}).get("disease", {}).get("evidences", {})
            if isinstance(evidences, dict) and evidences.get("count") == 0:
                result.setdefault("metadata", {})["note"] = (
                    "IntOGen returns 0 evidence rows for this query. "
                    "IntOGen only covers somatic tumor driver mutations — "
                    "it has no data for non-cancer diseases or non-driver genes. "
                    "For non-oncology phenotypes, use OpenTargets_get_evidence_by_datasource instead."
                )

        # OpenTargets_get_approved_indications: the query returns ALL indications
        # with their maxClinicalStage, so the tool -- despite its name -- listed
        # investigational (PHASE_1/2) diseases alongside approved ones (e.g.
        # selpercatinib: 17 rows, only 5 APPROVAL). A clinician trusting the
        # "approved" name would treat Phase-2 indications as approved. Filter to
        # APPROVAL-stage rows so the tool matches its name; the unfiltered list is
        # available via OpenTargets_get_drug_indications_by_chemblId.
        if (
            result.get("status") == "success"
            and self.tool_config.get("name")
            == "OpenTargets_get_approved_indications_by_drug_chemblId"
        ):
            indications = (result.get("data", {}).get("drug", {}) or {}).get(
                "indications"
            )
            if isinstance(indications, dict) and isinstance(
                indications.get("rows"), list
            ):
                approved = [
                    r
                    for r in indications["rows"]
                    if isinstance(r, dict) and r.get("maxClinicalStage") == "APPROVAL"
                ]
                indications["rows"] = approved
                indications["count"] = len(approved)

        # A diseaseIds-filtered list query (e.g. studies(diseaseIds: ...))
        # has no single entity to resolve to null, so the EFO->MONDO
        # not-found detection above never fires for it -- it just returns a
        # normal, misleadingly-empty count: 0 (confirmed live: EFO_0000676
        # for psoriasis silently returns 0 studies, while the current
        # MONDO_0005083 ID returns 79). Flag legacy EFO IDs specifically.
        if result.get("status") == "success":
            disease_ids = arguments.get("diseaseIds")
            if isinstance(disease_ids, list) and any(
                isinstance(d, str) and d.upper().startswith("EFO_") for d in disease_ids
            ):
                studies = result.get("data", {}).get("studies")
                if isinstance(studies, dict) and studies.get("count") == 0:
                    result.setdefault("metadata", {})["note"] = (
                        "0 studies found for a legacy EFO disease ID. OpenTargets "
                        "migrated most disease IDs from EFO to MONDO, so this may "
                        "be a stale ID rather than a genuine zero-studies result. "
                        "Look up the current MONDO ID with "
                        "OpenTargets_multi_entity_search_by_query_string."
                    )

        # If no results AND an argument contains '-', retry once with '-'
        # replaced by ' ' (rescues hyphenated names). The hyphen guard keeps a
        # genuine not-found (e.g. a stale efoId) from issuing a redundant
        # identical query.
        if result.get("status") != "success" and any(
            isinstance(v, str) and "-" in v for v in arguments.values()
        ):
            if "drugName" in arguments and isinstance(arguments["drugName"], str):
                arguments["drugName"] = arguments["drugName"].split("-")[0]
            modified_arguments = copy.deepcopy(arguments)
            for each_arg, arg_value in modified_arguments.items():
                if isinstance(arg_value, str) and "-" in arg_value:
                    modified_arguments[each_arg] = arg_value.replace("-", " ")
            result = super().run(modified_arguments)

        # Disclose partial pages. Open Targets pages every `count` + `rows`
        # collection and defaults to 25 rows when the query passes no page
        # size, but the response gives no hint that `rows` is a page: `count`
        # sits directly beside a shorter list. Confirmed live for
        # OpenTargets_get_drug_adverse_events_by_chemblId with CHEMBL521
        # (ibuprofen) -- `count: 55` beside 25 rows, silently dropping toxic
        # epidermal necrolysis, urticaria, systemic lupus erythematosus and
        # hepatic enzyme increased, exactly the signals a safety reviewer is
        # looking for. Same silent drop measured on
        # OpenTargets_get_publications_by_drug_chemblId (25 of 41523),
        # ..._get_target_interactions_by_ensemblID (25 of 8626) and
        # ..._get_diseases_phenotypes_by_target_ensembl (25 of 5638). Runs last
        # so it sees the final rows, including the approved-indications filter
        # above (which rewrites `count` to match, so nothing is flagged there).
        if result.get("status") == "success":
            truncated_rows = _ot_disclose_row_truncation(result.get("data"))
            if truncated_rows:
                parameters = self.tool_config.get("parameter", {}).get("properties", {})
                notes = []
                for _field, _returned, _count in truncated_rows:
                    # Only blame the API default when the page really is the
                    # default size; a tool that declares its own default (e.g.
                    # associatedTargets pages 50 at a time) would otherwise be
                    # described wrongly.
                    _why = (
                        " Open Targets defaults to a page size of "
                        f"{_OT_DEFAULT_PAGE_SIZE} when no page size is given."
                        if _returned == _OT_DEFAULT_PAGE_SIZE
                        else ""
                    )
                    notes.append(
                        f"PARTIAL RESULT: '{_field}' returned {_returned} of "
                        f"{_count} rows -- 'rows' is one page of the collection, "
                        f"not all of it.{_why} The {_count - _returned} rows not "
                        "shown are missing from this response only; their absence "
                        "here is NOT evidence they are absent from Open Targets. "
                        f"{_ot_more_rows_hint(parameters, _count)}"
                    )
                result.setdefault("metadata", {})["truncation_note"] = " ".join(notes)

        return result


@register_tool("OpentargetToolDrugNameMatch")
class OpentargetToolDrugNameMatch(GraphQLTool):
    def __init__(self, tool_config, drug_generic_tool=None):
        endpoint_url = "https://api.platform.opentargets.org/api/v4/graphql"
        self.drug_generic_tool = drug_generic_tool
        self.possible_drug_name_args = ["drugName"]
        super().__init__(tool_config, endpoint_url)

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)
        results = execute_query(
            endpoint_url=self.endpoint_url, query=self.query_schema, variables=arguments
        )
        if results is None:
            print(
                "No results found for the drug brand name. Trying with the generic name."
            )
            # Find which drug name argument was provided
            matched_arg = None
            for arg_name in self.possible_drug_name_args:
                if arg_name in arguments:
                    matched_arg = arg_name
                    break
            if matched_arg is None:
                print("No drug name found in the arguments.")
                return {"status": "error", "error": "No drug name found in arguments"}
            drug_name_results = self.drug_generic_tool.run(
                {"drug_name": arguments[matched_arg]}
            )
            if (
                drug_name_results is not None
                and "openfda.generic_name" in drug_name_results
            ):
                arguments[matched_arg] = drug_name_results["openfda.generic_name"]
                print(
                    "Found generic name. Trying with the generic name: ",
                    arguments[matched_arg],
                )
                results = execute_query(
                    endpoint_url=self.endpoint_url,
                    query=self.query_schema,
                    variables=arguments,
                )
        if results is None:
            return {"status": "error", "error": "No data returned from API"}
        return {"status": "success", "data": results.get("data", results)}


# `OpenTargetGenetics` was registered here against
# https://api.genetics.opentargets.org/graphql. That host no longer resolves --
# Open Targets retired the separate Genetics portal and folded it into the
# platform API -- and no tool config has ever used the type (0 of 2820, against
# 71 for OpenTarget and 10 for DiseaseTargetScoreTool). A registered type whose
# only possible outcome is a DNS failure is a trap for whoever next writes a
# config against it, so it is gone. The GWAS/variant tools that look like its
# successors (OpenTargets_get_variant_info, _get_gwas_study,
# _get_variant_credible_sets and the rest of opentarget_genetics_tools.json) are
# type OpenTarget and run against the platform endpoint, which is why they work.


# Open Targets' own default is not to carry this source's evidence up the
# disease ontology (`associatedTargets { datasources { id propagate } }` lists
# it as the only one). Asking with propagate:true changes its scores.
_OT_UNPROPAGATED_DATASOURCES = {"expression_atlas"}

# One page holds at most _OT_MAX_PAGE_SIZE rows, and turning pages loses rows:
# targets with equal scores come back in a different order each time, so one at
# a page boundary is repeated and another never shown (cancer/eva: 16,795 rows
# over 6 pages held 10,556 different targets). A longer answer is therefore
# read as slices by Ensembl ID prefix, each small enough for one page.
_OT_TARGET_ID_SLICES = [
    "ENSG000000",
    *(f"ENSG000001{digit}" for digit in range(10)),
    *(f"ENSG000002{digit}" for digit in range(10)),
    "ENSG000003",
]
# Open Targets refuses 7 full pages in one request as "too expensive".
_OT_SLICES_PER_REQUEST = 6

_OT_DATASOURCE_SCORES_FRAGMENT = """
fragment scores on AssociatedTargets {
  count
  rows { target { approvedSymbol id } datasourceScores { id score } }
}
"""

_OT_STRONGEST_SCORES_QUERY = (
    """
query strongestScores($efoId: String!, $datasources: [DatasourceSettingsInput!],
                      $order: String!, $size: Int!) {
  disease(efoId: $efoId) {
    id
    name
    all: associatedTargets(page: {index: 0, size: 1}) { count }
    scored: associatedTargets(datasources: $datasources, orderByScore: $order,
                              page: {index: 0, size: $size}) { ...scores }
  }
}
"""
    + _OT_DATASOURCE_SCORES_FRAGMENT
)

_OT_DISEASE_DATASOURCES_QUERY = """
query diseaseDatasources($efoId: String!, $size: Int!) {
  disease(efoId: $efoId) {
    associatedTargets(page: {index: 0, size: $size}) {
      rows { datasourceScores { id } }
    }
  }
}
"""


def _ot_score_slices_query(prefixes):
    slices = "\n".join(
        f"""slice{i}: associatedTargets(BFilter: "{prefix}", datasources: $datasources,
              orderByScore: $order, page: {{index: 0, size: $size}}) {{ ...scores }}"""
        for i, prefix in enumerate(prefixes)
    )
    return (
        "query scoreSlices($efoId: String!, $order: String!, $size: Int!, "
        "$datasources: [DatasourceSettingsInput!]) "
        f"{{ disease(efoId: $efoId) {{ {slices} }} }}{_OT_DATASOURCE_SCORES_FRAGMENT}"
    )


@register_tool("DiseaseTargetScoreTool")
class DiseaseTargetScoreTool(GraphQLTool):
    """Tool to extract disease-target association scores from specific data sources"""

    def __init__(self, tool_config, datasource_id=None):
        endpoint_url = "https://api.platform.opentargets.org/api/v4/graphql"
        # Get datasource_id from config if not provided as parameter
        self.datasource_id = datasource_id or tool_config.get("datasource_id")
        super().__init__(tool_config, endpoint_url)

    def _empty_result_error(self, arguments):
        return _ot_entity_not_found_message(arguments)

    @staticmethod
    def _scores_by_target(targets, datasource_id):
        """{target id: result row} for one ``associatedTargets`` page."""
        return {
            row["target"]["id"]: {
                "target_symbol": row["target"]["approvedSymbol"],
                "target_id": row["target"]["id"],
                "datasource": datasource_id,
                "score": source["score"],
            }
            for row in targets.get("rows", [])
            for source in row.get("datasourceScores", [])
            if source["id"] == datasource_id
        }

    def _query_or_none(self, query, variables):
        """A follow-up query: its failure must not lose what was already read."""
        try:
            response = execute_query(self.endpoint_url, query, variables)
        except requests.RequestException:
            return None
        return response and response["data"].get("disease")

    def run(self, arguments):
        """
        Every target with a score from one datasource, strongest first.

        Open Targets does the filtering and sorting. Arguments: efoId,
        datasourceId (unless the config names one). pageSize is still accepted
        but has no effect; it never limited the answer, only the batch size.
        """
        arguments = copy.deepcopy(arguments)
        efo_id = arguments.get("efoId")
        datasource_id = arguments.get("datasourceId", self.datasource_id)

        if not efo_id:
            return {"status": "error", "error": "efoId is required"}
        if not datasource_id:
            return {"status": "error", "error": "datasourceId is required"}

        renamed_from = None
        if datasource_id in _OT_RENAMED_DATASOURCES:
            renamed_from = datasource_id
            datasource_id = _OT_RENAMED_DATASOURCES[datasource_id]

        variables = {
            "efoId": efo_id,
            "datasources": [
                {
                    "id": datasource_id,
                    "weight": 1,
                    "propagate": datasource_id not in _OT_UNPROPAGATED_DATASOURCES,
                    "required": True,
                }
            ],
            "order": f"{datasource_id} desc",
            "size": _OT_MAX_PAGE_SIZE,
        }
        deadline = time.monotonic() + _DISEASE_TARGET_SCORE_TIME_BUDGET_S

        response = execute_query(
            self.endpoint_url, _OT_STRONGEST_SCORES_QUERY, variables
        )
        if response is None:
            return {"status": "error", "error": "No data returned from API"}
        # remove_none_and_empty_values() drops a null "disease" key: the ID did
        # not resolve, which is not the same as a disease without scores (#264).
        disease = response["data"].get("disease")
        if not disease:
            return {"status": "error", "error": self._empty_result_error(arguments)}

        total_count = disease["all"]["count"]
        total_scored = disease["scored"]["count"]
        scores = self._scores_by_target(disease["scored"], datasource_id)
        weakest_read = min((r["score"] for r in scores.values()), default=1)

        # More scores than one page holds: mostly europepmc, or a broad disease.
        # The weakest page may complete it; the slices do whatever ties hide.
        batches = [
            _OT_TARGET_ID_SLICES[i : i + _OT_SLICES_PER_REQUEST]
            for i in range(0, len(_OT_TARGET_ID_SLICES), _OT_SLICES_PER_REQUEST)
        ]
        if total_scored <= 2 * _OT_MAX_PAGE_SIZE:
            batches.insert(0, ["ENSG"])
        variables["order"] = f"{datasource_id} asc"
        stopped = None
        for prefixes in batches:
            if len(scores) >= total_scored:
                break
            if time.monotonic() >= deadline:
                stopped = "time"
                break
            slices = self._query_or_none(_ot_score_slices_query(prefixes), variables)
            if not slices:
                stopped = "failure"
                break
            for targets in slices.values():
                scores.update(self._scores_by_target(targets, datasource_id))

        # Equal scores arrive in a different order each time; the ID settles it.
        results = sorted(scores.values(), key=lambda r: (-r["score"], r["target_id"]))
        complete = len(results) >= total_scored

        data = {
            "disease_info": {
                "disease_id": disease["id"],
                "disease_name": disease["name"],
            },
            "datasource": datasource_id,
            # Open Targets' own count, so it holds even when target_scores is short.
            "total_targets_with_scores": total_scored,
            # The denominator: is that 12 of 45 targets or 12 of 4,500?
            "total_associated_targets": total_count,
            # Open Targets looks through all of them to answer; in an answer
            # that was cut short, only the targets listed can be vouched for.
            "targets_examined": total_count if complete else len(results),
            "scan_complete": complete,
            "target_scores": results,
        }
        if not complete:
            data["coverage_warning"] = (
                f"target_scores holds {len(results)} of the {total_scored} targets "
                f"with a '{datasource_id}' score. The strongest are all there: a "
                f"missing target scores {weakest_read:.4g} or less. A target's "
                "absence is not evidence that it has no score."
            )
            if stopped == "failure":
                data["coverage_warning"] += (
                    " A follow-up request to Open Targets failed; try again."
                )
        if renamed_from:
            data["datasource_rename_note"] = (
                f"Retired Open Targets datasource ID '{renamed_from}' remapped to "
                f"'{datasource_id}'. Use the current name directly to avoid this "
                "remapping."
            )
        if not total_scored and total_count:
            # Distinguish "this datasource has no scores for this disease" from
            # "that datasource ID does not exist any more" -- otherwise both look
            # like an empty success.
            data["note"] = (
                f"No target has a '{datasource_id}' score for this disease, which "
                f"has {total_count} associated targets."
            )
            strongest = self._query_or_none(
                _OT_DISEASE_DATASOURCES_QUERY,
                {"efoId": efo_id, "size": _OT_MAX_PAGE_SIZE},
            )
            if strongest:
                rows = strongest["associatedTargets"].get("rows", [])
                data["available_datasources"] = sorted(
                    {ds["id"] for r in rows for ds in r.get("datasourceScores", [])}
                )
                data["note"] += (
                    f" Datasource IDs present on the {len(rows)} most strongly "
                    "associated of them are listed in available_datasources."
                )
        if stopped == "time":
            data["truncated"] = True
            data["note"] = (
                f"Stopped after {_DISEASE_TARGET_SCORE_TIME_BUDGET_S:.0f}s with "
                f"{len(results)} of {total_scored} scores read. Query a more "
                "specific disease for a complete answer."
            )
        return {"status": "success", "data": data}
