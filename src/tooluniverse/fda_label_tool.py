# fda_label_tool.py
"""
FDA Drug Label tool for ToolUniverse.

Queries the openFDA drug label API to retrieve official FDA-approved
prescribing information including indications, dosing, contraindications,
warnings, drug interactions, and pharmacology.

API: https://open.fda.gov/apis/drug/label/
No authentication required. Supply FDA_API_KEY as a request credential or environment
fallback to raise the default ~40 req/min anonymous rate limit
(https://open.fda.gov/apis/authentication/).
"""

import re
import requests
from typing import Any

from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .fda_label_routes import normalise_route, route_clause
from .generic_drug_name import _is_same_drug
from .http_utils import redact_url_secrets, request_with_retry
from .openfda_paging import (
    MAX_SKIP,
    PAGING_LIMIT_NOTE,
    is_no_match,
    past_end_note,
    read_answer,
    total_if_past_end,
)
from .tool_registry import register_tool

FDA_LABEL_URL = "https://api.fda.gov/drug/label.json"

# Evidence for the vaccine sentence below, measured on the live API: both
# `openfda.generic_name.exact:*VACCINE*` and `openfda.generic_name:vaccine`
# return nothing, and YF-VAX, TYPHIM VI, FLUZONE, SHINGRIX and GARDASIL are all
# absent as brand names.
_NO_MATCH_SUGGESTION = (
    "Nothing matched this as a brand or generic name. Check the spelling, try "
    "the generic name instead of the brand (or vice versa), or drop dosage form "
    "and strength qualifiers. Note that vaccines and most other biologics are "
    "licensed under a BLA and are not published on the openFDA drug label "
    "endpoint at all."
)

# Placeholder values users sometimes leave in FDA_API_KEY; treat as "unset".
_API_KEY_PLACEHOLDERS = {"none", "null", "your_fda_key_here", "your_key_here"}

# Per-section character budget, by query_type.
#
# openFDA label sections are unbounded prose. Measured against the live API:
# a complete Prograf (tacrolimus) label is ~103,000 characters of section text,
# Humira ~86,000 and a warfarin label ~47,000; the single largest section seen
# was 28,292 characters (Prograf adverse_reactions).
#
# A section longer than the applied budget is cut, and every cut is disclosed
# at the top level of the response via `truncated` / `truncation_note`; callers
# override the budget with the `max_section_chars` argument (0 = no limit).
DEFAULT_SECTION_CHARS = {
    # FDA_get_drug_label advertises the *complete* prescribing information for
    # one drug, so its budget has to hold a whole clinical section. 25,000
    # characters keeps every section of the labels measured above intact except
    # Prograf's outsized adverse_reactions, and bounds one label at a few
    # hundred KB instead of being unbounded.
    "get": 25000,
    # FDA_search_drug_labels returns up to 20 records at once, so it stays a
    # deliberately compact summary view -- it just says so now instead of
    # presenting cut prose as complete.
    "search": 2000,
}
_FALLBACK_SECTION_CHARS = 2000

# Extracted record keys that hold free-text clinical prose and are therefore
# subject to the per-section budget. Identifier/metadata keys are not.
#
# openFDA carries a label in whichever format it was submitted in, and the two
# formats do not share section names. Partitioning the full drug/label corpus of
# 261,646 records by which warnings section a label has, measured against the
# live API (the same split `test_fda_label_plr_section_split` measures for the
# openfda_tool family; its counts are 7 records older, the corpus grows):
#
#   has warnings_and_cautions (PLR)                      46,930
#   has warnings only, no warnings_and_cautions         204,636
#   has neither                                          10,080
#
# So the PLR name alone reaches under a fifth of the corpus. Reading only it
# meant `warnings_and_precautions` came back null -- alongside
# `truncated: false`, i.e. an explicit "nothing was cut" -- for 204,636 of the
# 251,566 labels that do carry a warnings section, or 81% of them.
#
# This follows the label's vintage, not the drug: flumazenil is pre-PLR while
# naloxone and pralidoxime are PLR, so it is not specific to any therapeutic
# class. Flumazenil's WARNINGS ("Risk of Seizures ... not recommended in cases
# of serious cyclic antidepressant poisoning") was retrievable by field query
# the whole time; this extraction just never asked for it.
#
# `warnings_and_precautions` is NOT an openFDA field name -- it is the printed
# heading. It is used here only as the response key, mapped from whichever
# source section the label actually has.
_SECTION_FIELDS = (
    "boxed_warning",
    "indications_and_usage",
    "dosage_and_administration",
    "dosage_forms_and_strengths",
    "contraindications",
    "warnings_and_precautions",
    "adverse_reactions",
    "drug_interactions",
    "use_in_specific_populations",
    "precautions",
    "overdosage",
    "clinical_pharmacology",
    "mechanism_of_action",
    "pharmacodynamics",
    "pharmacokinetics",
    "nonclinical_toxicology",
    "clinical_studies",
)


def _phrase(field: str, text: str) -> str:
    """Bind `text` to `field` as a single quoted phrase.

    The escaping is the point: an unescaped quote in `text` closes the phrase
    early and turns the remainder into free-text terms OR-ed across the whole
    document. Measured on the live API, `indications_and_usage:"pain"` matches
    24,135 labels while `indications_and_usage:"pain" OR "x"` matches 57,661.
    Every query built from caller-supplied text goes through here.
    """
    escaped = text.strip().replace("\\", "\\\\").replace('"', '\\"')
    return f'{field}:"{escaped}"'


def _name_queries(field: str, drug_name: str) -> list[str]:
    """Build openFDA queries for `drug_name`, most precise first.

    Every term stays bound to `field`, which is what keeps a miss a miss.
    openFDA speaks Elasticsearch query_string syntax, where a bare field prefix
    binds to the FIRST token only: `openfda.generic_name:yellow fever vaccine`
    searches generic_name for "yellow", then searches the WHOLE document for
    "fever" and "vaccine" and OR-s the three together. Measured on the live API
    that matches 87,153 of the 261,639 labels in the corpus -- a third of it --
    and its top hit is naproxen, so an unbound query cannot be used to look up
    a drug by name.

    Two bound forms are tried:

    1. Exact phrase. Because openFDA analyses these name fields, a phrase also
       covers salt forms -- "tofacitinib" matches "TOFACITINIB CITRATE" (29
       labels, identical to the unquoted form) and "mefloquine" matches
       "MEFLOQUINE HYDROCHLORIDE".
    2. Every token AND-ed, each still bound to `field`. This recovers names
       written with different connectors or token order -- "amoxicillin
       clavulanate" finds the 166 "AMOXICILLIN AND CLAVULANATE POTASSIUM"
       labels that the phrase form misses -- while still guaranteeing that a
       hit contains all the search terms in the name field it matched. It is
       skipped for a single token, where it is identical to the phrase query.
    """
    queries = [_phrase(field, drug_name)]
    # Tokens come out of an alphanumeric-only split, so they need no escaping.
    tokens = [t for t in re.split(r"[^0-9A-Za-z]+", drug_name) if t]
    if len(tokens) > 1:
        anded = " AND ".join(f'"{t}"' for t in tokens)
        queries.append(f"{field}:({anded})")
    return queries


# Labels openFDA never linked to its drug records carry no `openfda` block, so
# they have no `openfda.brand_name` / `openfda.generic_name` for the name search
# to match. Measured on the live API: `_missing_:openfda` matches 177,901 labels,
# and they include current, approved prescription drugs -- TAGRISSO
# (osimertinib) is one, so both `openfda.generic_name:"osimertinib"` and
# `openfda.brand_name:"tagrisso"` return NOT_FOUND although its label is there.
#
# The only name field such a label has is `spl_product_data_elements`, the raw
# product text: "TAGRISSO osimertinib OSIMERTINIB OSIMERTINIB MANNITOL ...".
# That text also lists every ingredient, and searching it alone answers
# "magnesium stearate" with a gabapentin label (5,172 unlinked labels mention
# mannitol). Case does not separate the two -- some labels are written all in
# lower case ("Ambien zolpidem tartrate zolpidem tartrate zolpidem hypromelloses
# lactose magnesium stearate ...") -- but repetition does: each product block
# names the drug as brand, generic name, active ingredient and active moiety,
# while each inactive ingredient appears once. See `_names_product_itself`.
_PRODUCT_TEXT_FIELD = "spl_product_data_elements"
_PRODUCT_TEXT_FETCH = 50


def _names_product_itself(product_text: str, drug_name: str) -> bool:
    """True when `drug_name` is this label's product or generic name, not an ingredient.

    Looks at the first product block only -- a label with several strengths
    repeats the block, starting again at the brand name, which would otherwise
    repeat its inactive ingredients too. Within it, `drug_name` must open the
    block (the brand) or appear at least twice (generic name plus active
    ingredient): "TAGRISSO osimertinib OSIMERTINIB OSIMERTINIB MANNITOL ..."
    names osimertinib three times and mannitol once.
    """
    tokens = [t for t in re.split(r"[^0-9A-Za-z]+", drug_name) if t]
    words = product_text.split()
    if not tokens or not words:
        return False
    block = product_text.strip()
    brand = re.escape(words[0])
    repeat = re.search(
        rf"(?<!\S){brand}(?!\S)", block[len(words[0]) :], flags=re.IGNORECASE
    )
    if repeat:
        block = block[: len(words[0]) + repeat.start()]
    pattern = re.compile(
        r"(?<![0-9A-Za-z])"
        + r"[^0-9A-Za-z]+".join(map(re.escape, tokens))
        + r"(?![0-9A-Za-z])",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(block))
    return bool(matches) and (matches[0].start() == 0 or len(matches) >= 2)


def _with_route(query: str, route: str | None) -> str:
    return f"({query}) AND {route_clause(route)}" if route else query


def _and_clause(query: str, clause: str | None) -> str:
    """AND one more bound clause onto a query, or leave the query alone."""
    return f"({query}) AND ({clause})" if clause else query


def _route_argument(arguments: dict) -> tuple[str | None, str | None]:
    """(route, error) from the caller's optional `route`; (None, None) when absent."""
    route = arguments.get("route")
    if route is None or not str(route).strip():
        return None, None
    return normalise_route(route)


def _no_match_suggestion(route: str | None) -> str:
    if not route:
        return _NO_MATCH_SUGGESTION
    return (
        f"No label of this drug matched route {route}. Call again without route to "
        f"see which routes its labels have (each label's 'route' field); if that "
        f"finds nothing either: " + _NO_MATCH_SUGGESTION
    )


def _valid_api_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    return bool(v) and v.lower() not in _API_KEY_PLACEHOLDERS


def _ok(data: Any, **metadata: Any) -> dict:
    """Wrap a successful result in the standard ToolUniverse envelope.

    Error paths already return {status: error, ...}; this keeps the success
    path consistent with the project-wide {status, data, metadata} contract.
    """
    metadata.setdefault("source", "openFDA drug label")
    if isinstance(data, list):
        metadata.setdefault("count", len(data))
    return {"status": "success", "data": data, "metadata": metadata}


def _paging(total: int, returned: int, offset: int) -> dict:
    """Where this page lies among the matching labels, as answer metadata."""
    next_offset = offset + returned
    has_more = next_offset < total
    reachable = has_more and next_offset <= MAX_SKIP
    page = {
        "total": total,
        "returned": returned,
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_offset if reachable else None,
    }
    if has_more and not reachable:
        page["paging_limit_note"] = PAGING_LIMIT_NOTE
    elif total and offset >= total:
        page["past_end_note"] = past_end_note("offset", offset, total, "labels")
    return page


def _disclose_truncation(
    response: dict, truncated_fields: list[str], max_chars: int | None
) -> dict:
    """Attach the top-level truncation disclosure to a success envelope.

    `truncated` is always present (False when nothing was cut) so callers can
    rely on the key existing; `truncated_fields` and `truncation_note` appear
    only when something really was cut. The note names the affected sections,
    the budget that was applied, and the argument to raise it -- a flag that
    says "there is more" without saying how to get it is only half a disclosure.
    """
    fields = sorted(set(truncated_fields))
    response["truncated"] = bool(fields)
    if fields:
        response["truncated_fields"] = fields
        response["truncation_note"] = (
            f"{len(fields)} label section(s) exceeded max_section_chars="
            f"{max_chars} and were cut mid-text: {', '.join(fields)}. "
            "Pass a larger max_section_chars (or max_section_chars=0 for no "
            "limit) to retrieve these sections in full."
        )
    return response


def _apply_section_limit(record: dict, max_chars: int | None) -> tuple[dict, list[str]]:
    """Cut every clinical section of an extracted record down to `max_chars`.

    Returns the limited record plus the names of the sections that were cut, so
    the caller can disclose them. `max_chars=None` means no limit.
    """
    if max_chars is None:
        return record, []
    truncated_fields: list[str] = []
    limited = dict(record)
    for key in _SECTION_FIELDS:
        text = record.get(key)
        if isinstance(text, str) and len(text) > max_chars:
            limited[key] = text[:max_chars]
            truncated_fields.append(key)
    return limited, truncated_fields


def _extract_label(
    result: dict, max_chars: int | None = None
) -> tuple[dict, list[str]]:
    """Extract key clinical sections from a raw openFDA label record.

    Returns the extracted record plus the names of the sections that had to be
    cut to fit `max_chars` (empty when `max_chars` is None, meaning no limit).
    """
    openfda = result.get("openfda", {})
    brand = openfda.get("brand_name", [])
    generic = openfda.get("generic_name", [])
    mfr = openfda.get("manufacturer_name", [])
    route = openfda.get("route", [])
    pharm = openfda.get("pharm_class_epc", [])
    rxcui = openfda.get("rxcui", [])

    def first(lst, sep=" / "):
        return sep.join(lst[:2]) if lst else None

    def section(key):
        val = result.get(key, [])
        return " ".join(val) if val else None

    record = {
        "brand_name": first(brand),
        "generic_name": first(generic),
        "manufacturer": first(mfr),
        "route": first(route),
        "pharm_class": first(pharm),
        "rxcui": rxcui[:5] if rxcui else None,
        "boxed_warning": section("boxed_warning"),
        "indications_and_usage": section("indications_and_usage"),
        "dosage_and_administration": section("dosage_and_administration"),
        "dosage_forms_and_strengths": section("dosage_forms_and_strengths"),
        "contraindications": section("contraindications"),
        # PLR heading first, then the pre-PLR WARNINGS section; see the note on
        # _SECTION_FIELDS for why the fallback is needed and how much it covers.
        "warnings_and_precautions": section("warnings_and_cautions")
        or section("warnings"),
        "adverse_reactions": section("adverse_reactions"),
        "drug_interactions": section("drug_interactions"),
        "use_in_specific_populations": section("use_in_specific_populations"),
        # SPL section 10, OVERDOSAGE: signs, symptoms and management of an
        # overdose. Its own numbered section, never folded into any other, so
        # reading only the sections above dropped it entirely -- measured on
        # the live API it is present on 85,119 labels. For a tool advertising
        # the "complete" prescribing information this is core clinical content
        # (for warfarin, the vitamin-K reversal guidance).
        "overdosage": section("overdosage"),
        # On a pre-PLR label the PRECAUTIONS section is where drug-interaction,
        # pediatric- and geriatric-use guidance is subheaded when the label has
        # no separate top-level section for it -- 18,821 labels have
        # `precautions` and no `drug_interactions` at all. (Many pre-PLR labels
        # do expose `drug_interactions` separately, and that is already read
        # above; PRECAUTIONS is not a replacement for it, it is the fallback
        # home for the same material.) Returned under its own name rather than
        # folded into the PLR keys, so provenance stays exact.
        # `general_precautions` is the same section under an alternate name on
        # 25,729 labels, 725 of which have no `precautions` at all.
        "precautions": section("precautions") or section("general_precautions"),
        "clinical_pharmacology": section("clinical_pharmacology"),
        "mechanism_of_action": section("mechanism_of_action"),
        # SPL 12.2 and 12.3. On a PLR label openFDA keeps these inside
        # clinical_pharmacology, but it also exposes them as their own fields
        # (pharmacokinetics on 51,757 labels, pharmacodynamics on 33,182), and
        # pharmacokinetics is named in this tool's own description as a section
        # it returns -- yet no field carried it. Surfaced the same way
        # mechanism_of_action already is, so the promised section has a home
        # even on labels where clinical_pharmacology is absent or split.
        "pharmacodynamics": section("pharmacodynamics"),
        "pharmacokinetics": section("pharmacokinetics"),
        # SPL section 13 (carcinogenesis/mutagenesis/fertility and other
        # nonclinical findings, 42,453 labels) and section 14 (CLINICAL
        # STUDIES, 47,407 labels). Both are their own numbered sections, not
        # part of any section returned above, so they were dropped whole from
        # a tool that advertises "all clinical sections".
        "nonclinical_toxicology": section("nonclinical_toxicology"),
        "clinical_studies": section("clinical_studies"),
        "spl_id": result.get("id"),
    }
    if not record["brand_name"] and not record["generic_name"]:
        # An unlinked label: say what the product is, from the label's own text.
        product = section(_PRODUCT_TEXT_FIELD)
        record["product"] = product[:200] if product else None
    return _apply_section_limit(record, max_chars)


class _RetryableGet:
    """Adapts ``request_with_retry``'s session protocol onto ``requests.get``.

    openFDA throttles per minute as well as per day, so a burst of label
    lookups can hit 429 even with a valid key; these calls used to go straight
    to ``raise_for_status()`` and fail. Routing them through the shared helper
    reuses its backoff and ``Retry-After`` handling.

    The indirection keeps this module's HTTP surface as ``requests.get`` rather
    than ``requests.request``, so the call shape stays what it has always been.
    ``requests`` is resolved at call time, not captured at import.
    """

    @staticmethod
    def request(method, url, **kwargs):
        # Forward only what the caller actually set. request_with_retry always
        # passes headers/json/data, and sending those as explicit ``None`` would
        # change the call signature this module has always used.
        return requests.get(url, **{k: v for k, v in kwargs.items() if v is not None})


def _label_of(drug_name: str, labels: list[dict]) -> dict:
    """The first label of the drug asked for; the search only matches words.

    It answers "insulin" with Admelog (insulin lispro) and "interferon" with a
    homeopathic mixture. Raises ``NotOneRecord`` naming the drugs found instead.
    """

    def brand(label):
        return label.get("brand_name") or ""

    def generic(label):
        return label.get("generic_name") or ""

    # openFDA linked these to no name; the search checked their own text.
    if not any(brand(label) or generic(label) for label in labels):
        return labels[0]

    asked = drug_name.strip().lower()
    plain = re.sub(r"\b(and|with)\b", " ", asked)

    def same_drug(label):
        filed = re.sub(r"\b(and|with)\b", " ", generic(label).lower())
        return bool(filed.strip()) and (
            _is_same_drug(filed, plain) or _is_same_drug(plain, filed)
        )

    # A brand with an addition (Basaglar KwikPen) is that brand while every
    # product found under it holds the same drug; Tylenol is several.
    family = {
        generic(label).lower()
        for label in labels
        if brand(label).lower().startswith(f"{asked} ")
    }
    one_drug = len(family) == 1 and not min(family).startswith(asked)

    # Any label of the drug will do, so the drug is what must be one.
    return the_one_named(
        drug_name,
        labels,
        (
            lambda label: [brand(label), generic(label)],
            lambda label: [drug_name] if same_drug(label) else [],
            lambda label: (
                [drug_name]
                if one_drug and brand(label).lower().startswith(f"{asked} ")
                else []
            ),
        ),
        id_of=lambda label: asked,
        describe=lambda label: f"{brand(label)} ({generic(label)[:80]})",
        what="drugs whose FDA labels were",
        pass_instead="Pass the full brand or generic name of the one you mean.",
    )[0]


@register_tool("FDALabelTool")
class FDALabelTool(BaseTool):
    """
    Tool for querying FDA-approved drug label (prescribing information).

    Supports searching by drug name, indication, or listing drug classes.
    Returns official FDA clinical content: indications, dosing,
    contraindications, warnings, drug interactions, and adverse reactions.
    """

    def __init__(self, tool_config: dict[str, Any]):
        super().__init__(tool_config)
        self.query_type = tool_config.get("fields", {}).get("query_type", "search")

    @property
    def api_key(self):
        """Resolve the optional openFDA key from the active request."""

        return self.credential("FDA_API_KEY")

    def _params(self, **kwargs: Any) -> dict:
        """Build request params, adding api_key when a valid FDA_API_KEY is set.

        openFDA's anonymous tier is heavily rate-limited (~40 req/min); an
        API key raises that substantially. See https://open.fda.gov/apis/authentication/
        """
        if _valid_api_key(self.api_key):
            kwargs["api_key"] = self.api_key
        return kwargs

    def _max_section_chars(self, arguments: dict) -> int | None:
        """Resolve the per-section character budget for this call.

        Returns None when the caller asked for no limit (max_section_chars <= 0).
        """
        default = DEFAULT_SECTION_CHARS.get(self.query_type, _FALLBACK_SECTION_CHARS)
        raw = arguments.get("max_section_chars")
        if raw is None:
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return default
        return value if value > 0 else None

    def run(self, arguments: dict[str, Any]) -> Any:
        try:
            qt = self.query_type
            if qt == "search":
                return self._search(arguments)
            elif qt == "get":
                return self._get_label(arguments)
            elif qt == "list_classes":
                return self._list_classes(arguments)
            return {"status": "error", "error": f"Unknown query_type: {qt}"}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "openFDA request timed out"}
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"openFDA request failed: {redact_url_secrets(str(e))}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {redact_url_secrets(str(e))}",
            }

    def _ask(self, search: str, limit: int, **paging: int) -> dict:
        """One openFDA answer, "No matches found!" included; raises on a failure."""
        return read_answer(
            request_with_retry(
                _RetryableGet,
                "GET",
                FDA_LABEL_URL,
                params=self._params(search=search, limit=limit, **paging),
                timeout=20,
            )
        )

    def _page(self, search: str, limit: int, offset: int) -> tuple[list[dict], int]:
        """One page of labels, and how many match in all even when the page is empty."""
        body = self._ask(search, limit, skip=offset)
        if is_no_match(body):
            total = total_if_past_end(offset, lambda: self._ask(search, 1, skip=0))
            return [], total or 0
        results = body.get("results", [])
        total = body.get("meta", {}).get("results", {}).get("total", len(results))
        return results, total

    def _query_drug_fields(
        self,
        drug_name: str,
        limit: int,
        max_chars: int | None = None,
        route: str | None = None,
        offset: int = 0,
        extra: str | None = None,
    ) -> tuple[list[dict] | None, list[str], dict]:
        """Search generic_name then brand_name, exact phrase then all-tokens,
        then the product text of labels openFDA never linked.

        Returns (extracted label results, truncated section names, paging) on
        the first match, or (None, [], {}) if no results found. A query that has
        matches, but none left at `offset`, is that first match too: a looser
        query would page through other labels. `paging` carries
        the match `total` and the `matched_query`. See `_name_queries` for the
        query forms and why every term has to stay bound to the name field.
        A `route` (openFDA's spelling) is ANDed onto every query, and so is
        `extra` -- the caller's `indication` clause, which used to be dropped
        whenever a drug_name was also given.
        """
        for field in ("openfda.generic_name", "openfda.brand_name"):
            for q in _name_queries(field, drug_name):
                sent = _and_clause(_with_route(q, route), extra)
                results, total = self._page(sent, limit, offset)
                if results or offset >= total > 0:
                    labels, truncated = self._extract_all(results, max_chars)
                    return labels, truncated, {"total": total, "matched_query": sent}
        return self._query_unlinked_labels(
            drug_name, limit, max_chars, route, offset, extra
        )

    def _query_unlinked_labels(
        self,
        drug_name: str,
        limit: int,
        max_chars: int | None,
        route: str | None,
        offset: int = 0,
        extra: str | None = None,
    ) -> tuple[list[dict] | None, list[str], dict]:
        """Last resort: labels openFDA never linked, found by their product text.

        Runs only after every `openfda` name query missed, so it cannot change
        an answer the linked labels already give. See `_names_product_itself`
        for why matches in the ingredient lists are dropped. The ingredient
        filter runs locally, so `offset` pages the filtered list here rather
        than being sent upstream as `skip`.
        """
        fetch = min(max(offset + limit, _PRODUCT_TEXT_FETCH), 1000)
        q = _and_clause(
            _with_route(_phrase(_PRODUCT_TEXT_FIELD, drug_name), route), extra
        )
        body = self._ask(q, fetch)
        if is_no_match(body):
            return None, [], {}
        fetched = body.get("results", [])
        own = [
            r
            for r in fetched
            if not r.get("openfda")
            and _names_product_itself(
                " ".join(r.get(_PRODUCT_TEXT_FIELD) or []), drug_name
            )
        ]
        if not own:
            return None, [], {}
        page = own[offset : offset + limit]
        upstream_total = (
            body.get("meta", {}).get("results", {}).get("total", len(fetched))
        )
        labels, truncated = self._extract_all(page, max_chars)
        return (
            labels,
            truncated,
            {
                "total": len(own),
                "total_is_exact": upstream_total <= len(fetched),
                "matched_query": q,
            },
        )

    @staticmethod
    def _extract_all(
        results: list[dict], max_chars: int | None
    ) -> tuple[list[dict], list[str]]:
        labels: list[dict] = []
        truncated: list[str] = []
        for r in results:
            record, cut = _extract_label(r, max_chars)
            labels.append(record)
            truncated.extend(cut)
        return labels, truncated

    def _search(self, arguments: dict) -> Any:
        drug_name = arguments.get("drug_name")
        indication = arguments.get("indication")
        limit = min(int(arguments.get("limit", 5)), 20)
        max_chars = self._max_section_chars(arguments)
        offset = max(0, int(arguments.get("offset", 0)))

        if not drug_name and not indication:
            return {"status": "error", "error": "Provide drug_name or indication"}

        route, error = _route_argument(arguments)
        if error:
            return {"status": "error", "error": error}
        if drug_name:
            # 'indication' used to be dropped on the floor whenever a drug_name
            # came with it: the request went out as the name query alone and the
            # metadata named drug_name as the only field, so "lisinopril labels
            # for hypertension" and "lisinopril labels for glaucoma" returned the
            # same 230 labels. openFDA ANDs the two clauses
            # (openfda.generic_name:"lisinopril" AND
            # (indications_and_usage:"glaucoma") is NOT_FOUND).
            clause = (
                _phrase("indications_and_usage", indication) if indication else None
            )
            labels, truncated, paging = self._query_drug_fields(
                drug_name, limit, max_chars, route, offset, clause
            )
            labels = labels or []
            total = paging.get("total", 0)
            extra = {}
            if "total_is_exact" in paging:
                extra["total_is_exact"] = paging["total_is_exact"]
            response = _disclose_truncation(
                _ok(
                    labels,
                    query=drug_name,
                    query_field="drug_name+indication" if indication else "drug_name",
                    max_section_chars=max_chars or 0,
                    **({"route": route} if route else {}),
                    **({"indication": indication} if indication else {}),
                    matched_query=paging.get("matched_query"),
                    **_paging(total, len(labels), offset),
                    **extra,
                ),
                truncated,
                max_chars,
            )
            if not total:
                response["suggestion"] = (
                    f"No label matched both drug_name={drug_name!r} and "
                    f"indication={indication!r}. The two are ANDed, so this can mean "
                    "either that openFDA has no such drug or that its labels do not "
                    "carry that indication: drop the indication to tell them apart."
                    if indication
                    else _no_match_suggestion(route)
                )
            return response

        q = _with_route(_phrase("indications_and_usage", indication), route)
        results, total = self._page(q, limit, offset)
        labels, truncated = self._extract_all(results, max_chars)
        return _disclose_truncation(
            _ok(
                labels,
                query=indication,
                query_field="indication",
                max_section_chars=max_chars or 0,
                **_paging(total, len(labels), offset),
            ),
            truncated,
            max_chars,
        )

    def _get_label(self, arguments: dict) -> Any:
        drug_name = arguments.get("drug_name", "")
        if not drug_name:
            return {"status": "error", "error": "drug_name is required"}

        max_chars = self._max_section_chars(arguments)
        route, error = _route_argument(arguments)
        if error:
            return {"status": "error", "error": error}

        # Fetch candidates untruncated so the best-match choice below is made on
        # complete records, and only the record we actually return gets cut --
        # otherwise the disclosure would name sections from discarded matches.
        results, _, _ = self._query_drug_fields(
            drug_name, limit=10, max_chars=None, route=route
        )
        if not results:
            return {
                "status": "error",
                "error": f"No FDA label found for '{drug_name}'"
                + (f" with route {route}" if route else ""),
                "suggestion": _no_match_suggestion(route),
            }

        try:
            chosen = _label_of(drug_name, results)
        except NotOneRecord as error:
            return {"status": "error", "error": str(error)}
        label, truncated = _apply_section_limit(chosen, max_chars)
        return _disclose_truncation(
            _ok(
                label,
                query=drug_name,
                max_section_chars=max_chars or 0,
                **({"route": route} if route else {}),
            ),
            truncated,
            max_chars,
        )

    def _list_classes(self, arguments: dict) -> Any:
        limit = min(int(arguments.get("limit", 20)), 100)
        offset = max(0, int(arguments.get("offset", 0)))
        resp = request_with_retry(
            _RetryableGet,
            "GET",
            FDA_LABEL_URL,
            params=self._params(
                count="openfda.pharm_class_epc.exact",
                limit=1000,
            ),
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results", [])
        page = results[offset : offset + limit]
        classes = [{"drug_class": r["term"], "count": r["count"]} for r in page]
        accessible_total = len(results)
        next_offset = offset + len(classes)
        has_more = next_offset < accessible_total
        return _ok(
            classes,
            accessible_total=accessible_total,
            total_is_exact=accessible_total < 1000,
            returned=len(classes),
            offset=offset,
            has_more=has_more,
            next_offset=next_offset if has_more else None,
        )
