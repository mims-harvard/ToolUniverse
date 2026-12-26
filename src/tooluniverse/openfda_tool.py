import collections
import copy
import hashlib
import json
import re
import threading
from typing import Any, Dict

import requests

from .base_rest_tool import BaseRESTTool
from .base_tool import BaseTool
from .fda_label_routes import normalise_route, route_clause
from .openfda_adv_tool import faers_drug_name_clause
from .openfda_paging import is_no_match, matching_total, past_end_note
from .tool_registry import register_tool
import urllib.parse

# Cache for GraphQL query to avoid repeated string operations
_OPENTARGETS_DRUG_NAMES_QUERY = None
_OPENTARGETS_ENDPOINT = "https://api.platform.opentargets.org/api/v4/graphql"

# ===== PLR vs legacy label-section siblings =====
#
# An FDA label carries its safety content under DIFFERENT section names depending
# on the format it was written in:
#
#   * "PLR" (Physician Labeling Rule, 2006-) labels use `warnings_and_cautions`
#     (rendered as "5 WARNINGS AND PRECAUTIONS") and usually have NO `warnings`
#     section at all.
#   * Legacy / OTC-monograph labels use `warnings` (and `precautions`) and
#     usually have NO `warnings_and_cautions` section.
#
# Measured against openFDA drug/label on 2026-08-11 (`search=_exists_:<field>&limit=0`):
#
#   total labels (_exists_:effective_time)            261,639
#   _exists_:warnings                                 208,073
#   _exists_:warnings_and_cautions                     46,925
#   _exists_:boxed_warning                             33,054
#   _exists_:precautions                               47,085
#   warnings AND warnings_and_cautions                  3,439
#   warnings_and_cautions AND NOT warnings             43,486  <-- PLR-only
#   warnings AND NOT warnings_and_cautions            204,634  <-- legacy-only
#   warnings_and_cautions AND NOT warnings
#                          AND NOT boxed_warning       25,874
#
# Cross-checked against `dosage_forms_and_strengths`, a section that only exists
# in the PLR format (43,402 labels): 42,055 of those (96.9%) carry
# `warnings_and_cautions` and only 1,447 (3.3%) carry `warnings`; conversely, of
# the 218,237 non-PLR labels, 206,626 carry `warnings` and only 4,870 carry
# `warnings_and_cautions`. The split is the label format, not the drug.
#
# Consequence for a tool that queries exactly one of these names: for every label
# of the other vintage it returns `<section>: None` and reports `status: success`.
# Read literally that says "this drug has no warnings". Live example --
# GIAPREZA (angiotensin II), a vasopressor whose defining safety issue is
# thrombosis, has `warnings: None` and `boxed_warning: None` but a populated
# `warnings_and_cautions` reading "5. WARNINGS AND PRECAUTIONS There is a
# potential for venous and arterial thrombotic and thromboembolic events in
# patients who receive GIAPREZA. Use concurrent venous thromboembolism (VTE)
# prophylaxis. ... (13% vs. 5%) ...".
#
# The maps below let `search_openfda` notice that situation and say so, instead
# of returning a structurally-null answer that reads as an all-clear. They are
# used for annotation only -- the requested section keys are always left exactly
# as openFDA reported them (usually `None`), and sibling content is added under
# the sibling's OWN name so provenance is never misrepresented.
#
# NOTE: `warnings_and_precautions` is deliberately absent -- it is the human
# heading text, not an openFDA field. It does not appear in openFDA's searchable
# field list for drug/label and `search=_exists_:warnings_and_precautions`
# returns NOT_FOUND.
LABEL_SECTION_SIBLINGS = {
    "warnings": [
        "warnings_and_cautions",
        "boxed_warning",
        "precautions",
        "general_precautions",
    ],
    "warnings_and_cautions": [
        "warnings",
        "boxed_warning",
        "precautions",
        "general_precautions",
    ],
    "boxed_warning": ["warnings_and_cautions", "warnings"],
    "precautions": ["warnings_and_cautions", "warnings", "general_precautions"],
    "general_precautions": ["precautions", "warnings_and_cautions", "warnings"],
    "adverse_reactions": ["warnings_and_cautions", "warnings", "boxed_warning"],
    "contraindications": ["warnings_and_cautions", "warnings"],
    "drug_interactions": ["warnings_and_cautions", "warnings", "precautions"],
    "other_safety_information": ["warnings_and_cautions", "warnings"],
    "user_safety_warnings": ["warnings", "warnings_and_cautions"],
}

# Which ToolUniverse tool returns each label section, so the note can name a
# concrete next call instead of an openFDA field name the caller cannot use.
LABEL_SECTION_TOOLS = {
    "warnings": "FDA_get_warnings_by_drug_name",
    "warnings_and_cautions": "FDA_get_warnings_and_cautions_by_drug_name",
    "boxed_warning": "FDA_get_boxed_warning_info_by_drug_name",
    "precautions": "FDA_get_precautions_by_drug_name",
    "general_precautions": "FDA_get_general_precautions_by_drug_name",
    "adverse_reactions": "FDA_get_adverse_reactions_by_drug_name",
    "contraindications": "FDA_get_contraindications_by_drug_name",
    "drug_interactions": "FDA_get_drug_interactions_by_drug_name",
    "other_safety_information": "FDA_get_other_safety_info_by_drug_name",
    "user_safety_warnings": "FDA_get_user_safety_warning_by_drug_names",
}

# The label sections a prescribing or dispensing decision usually turns on, in
# label order. A label tool returns one section, so a caller who asked for a
# drug's interactions was never told that the same label also carries a boxed
# warning or a pregnancy section; the name-based label tools now say which of
# these the returned labels carry, and the tool for each (`other_section_tools`).
# The label sections that make a tool a pharmacology tool. openFDA carries
# FDA's own structured pharmacologic class on every label -- pharm_class_moa
# "Cyclooxygenase Inhibitors [MoA]", pharm_class_epc the established class,
# pharm_class_cs the chemical one -- and not one of the eight tools named for
# mechanism or pharmacology asked for any of them.
# `FDA_get_mechanism_of_action_by_drug_name` returned the free-text section
# and not the curated one-line answer, and
# `FDA_get_drug_names_by_mechanism_of_action` searched that free text and
# returned brand and generic names alone.
PHARMACOLOGY_SECTIONS = frozenset(
    {
        "mechanism_of_action",
        "pharmacodynamics",
        "pharmacokinetics",
        "clinical_pharmacology",
        "animal_pharmacology_and_or_toxicology",
    }
)

LABEL_DECISION_SECTIONS = (
    "boxed_warning",
    "indications_and_usage",
    "dosage_and_administration",
    "dosage_forms_and_strengths",
    "contraindications",
    "warnings_and_cautions",
    "warnings",
    "precautions",
    # The older labels carry the same content under this name -- dexamethasone
    # has a general_precautions section and no precautions one -- and it was
    # the only section with an entry in LABEL_SECTION_TOOLS that this tuple
    # left out, so the sibling disclosure never mentioned it.
    "general_precautions",
    "adverse_reactions",
    "drug_interactions",
    "use_in_specific_populations",
    "pregnancy",
    "nursing_mothers",
    "pediatric_use",
    "geriatric_use",
    "overdosage",
    "clinical_pharmacology",
    "pharmacokinetics",
    "do_not_use",
    "ask_doctor",
    "when_using",
    "stop_use",
    # These two have tools in LABEL_SECTION_TOOLS and were not checked here,
    # so `other_section_tools` could never name them -- a tool nobody would be
    # told to call. test_general_precautions_is_a_decision_section asserts the
    # invariant: every section with a tool is a section the disclosure checks.
    "other_safety_information",
    "user_safety_warnings",
)
# Tools for the decision sections LABEL_SECTION_TOOLS has no entry for. That map
# is not extended, because it also decides which sections the NOT_FOUND probe
# reports as present.
_DECISION_SECTION_TOOLS = {
    "indications_and_usage": "FDA_get_indications_by_drug_name",
    "dosage_and_administration": "FDA_get_dosage_and_storage_information_by_drug_name",
    "dosage_forms_and_strengths": "FDA_get_dosage_forms_and_strengths_by_drug_name",
    "use_in_specific_populations": "FDA_get_population_use_info_by_drug_name",
    "pregnancy": "FDA_get_pregnancy_effects_info_by_drug_name",
    "nursing_mothers": "FDA_get_info_for_nursing_mothers_by_drug_name",
    "pediatric_use": "FDA_get_pediatric_use_info_by_drug_name",
    "geriatric_use": "FDA_get_geriatric_use_info_by_drug_name",
    "overdosage": "FDA_get_overdosage_info_by_drug_name",
    "clinical_pharmacology": "FDA_get_clinical_pharmacology_by_drug_name",
    "pharmacokinetics": "FDA_get_pharmacokinetics_by_drug_name",
    "do_not_use": "FDA_get_do_not_use_info_by_drug_name",
    "ask_doctor": "FDA_get_conditions_info_for_doctor_consult_by_drug_name",
    "when_using": "FDA_get_when_using_info",
    "stop_use": "FDA_get_stop_use_info_by_drug_name",
}


def _section_tool(section):
    return LABEL_SECTION_TOOLS.get(section) or _DECISION_SECTION_TOOLS.get(section)


def _get_drug_names_query():
    """Get the GraphQL query for drug names (cached)"""
    global _OPENTARGETS_DRUG_NAMES_QUERY
    if _OPENTARGETS_DRUG_NAMES_QUERY is None:
        _OPENTARGETS_DRUG_NAMES_QUERY = (
            "\n      query drugNames($chemblId: String!) {\n        "
            "drug(chemblId: $chemblId) {\n          id\n          name\n          "  # noqa: E501
            "tradeNames\n          synonyms\n        }\n      }\n    "
        )
    return _OPENTARGETS_DRUG_NAMES_QUERY


def _execute_opentargets_query(chembl_id):
    """Directly execute OpenTargets GraphQL query (most efficient)"""
    try:
        from tooluniverse.graphql_tool import execute_query

        query = _get_drug_names_query()
        variables = {"chemblId": chembl_id}
        return execute_query(
            endpoint_url=_OPENTARGETS_ENDPOINT, query=query, variables=variables
        )
    except ImportError:
        # Fallback if graphql_tool not available
        import requests

        query = _get_drug_names_query()
        variables = {"chemblId": chembl_id}
        # Fix-47-5: same missing-timeout defect as the openFDA calls below --
        # this one is only reachable if graphql_tool fails to import, but an
        # unbounded POST hangs the tool just as completely from a fallback
        # path as from the main one. The primary path already passes
        # timeout=30 (graphql_tool.execute_query), so this matches it.
        response = requests.post(
            _OPENTARGETS_ENDPOINT,
            json={"query": query, "variables": variables},
            timeout=30,
        )
        try:
            result = response.json()
            if "errors" in result:
                return None
            return result
        except Exception:
            return None


def check_keys_present(api_capabilities_dict, keys):
    for key in keys:
        levels = key.split(".")
        current_dict = api_capabilities_dict
        key_present = True
        for level in levels:
            if level not in current_dict:
                print(f"Key '{level}' not found in dictionary.")
                key_present = False
                break
            if "properties" in current_dict[level]:
                current_dict = current_dict[level]["properties"]
            else:
                current_dict = current_dict[level]
    return key_present


# openFDA fields that are IDENTIFIERS or name blocks rather than prose, and so
# must be copied verbatim rather than keyword-trimmed.
#
# Keyword trimming keeps the sentences of a long label section that mention the
# caller's search terms. An identifier has no sentences, so trimming one returns
# the empty string -- and "" is then published as if it were the field's value.
# Measured live 2026-08-12:
#
#   FDA_get_drug_label_info_by_field_value
#     {"field": "precautions", "field_value": "Loa loa",
#      "return_fields": ["id", "set_id", "openfda.generic_name"]}
#   -> "id": "", "set_id": "", while openfda.generic_name populated correctly
#
# The SPL set id is the only stable handle for a label version, and the tool's
# own description recommends both fields, so the loss is silent and total: even
# round-tripping a known set_id back into the tool matched the right label and
# still returned "".
#
# This replaces a hard-coded `key != "openfda" and key != "generic_name" and
# key != "brand_name"` chain. The rule was always "don't trim non-prose", but
# stating it as a named set is what lets a new identifier field be added in one
# place instead of growing another `and key != ...`.
NEVER_KEYWORD_TRIMMED = frozenset(
    {
        # Name blocks -- short values where a keyword filter can only destroy.
        "openfda",
        "generic_name",
        "brand_name",
        "substance_name",
        "manufacturer_name",
        "spl_product_data_elements",
        # Document identifiers and versioning.
        "id",
        "set_id",
        "spl_id",
        "spl_set_id",
        "application_number",
        "product_ndc",
        "effective_time",
        "version",
        "rxcui",
        "unii",
    }
)


def contributes_content_keywords(field):
    """Whether a searched field's value may also trim returned section text.

    The keyword filter exists to cut a long label section down to the sentences
    that match what was searched for. That only makes sense when the search term
    is content. An identifier, a version stamp or a name block says nothing
    about which sentences matter, so using it as a content filter can only
    delete text: fetching a label by ``id`` and asking for its sections used to
    come back empty for exactly this reason.
    """
    if isinstance(field, tuple):
        return all(contributes_content_keywords(part) for part in field)
    return str(field).split(".")[-1] not in NEVER_KEYWORD_TRIMMED


def extract_nested_fields(
    records,
    fields,
    keywords=None,
    identity_fields=None,
    sibling_sections=None,
    other_sections=None,
):
    """
    Recursively extracts nested fields from a list of dictionaries.

    :param records: List of dictionaries from which to extract fields
    :param fields: List of nested fields to extract, each specified with dot notation (e.g., 'openfda.brand_name')
    :param keywords: Optional keyword list used to trim long sections down to
        matching sentences. ``*_table`` fields are never trimmed.
    :param identity_fields: Optional extra fields copied verbatim (never keyword
        trimmed) onto every kept record. They exist so a caller can identify the
        product when the ``openfda`` block is empty. They deliberately do NOT
        take part in the "did we extract anything at all?" test below, so adding
        one can never resurrect a record that would otherwise have been dropped.
    :param sibling_sections: Optional ``{requested_section: [sibling, ...]}`` map
        (see ``LABEL_SECTION_SIBLINGS``). When every requested section listed in
        the map came back empty for a record but the raw label carries one of the
        siblings, the sibling is copied onto the record under its OWN key and its
        name is listed in ``related_sections_present``. This is what stops a
        PLR-format label from being reported as ``warnings: None`` with nothing
        else said. Like ``identity_fields`` it runs AFTER the keep test, so it
        can never resurrect a record that would otherwise have been dropped, and
        it never overwrites a key that extraction already populated.
    :param other_sections: Optional section names (see
        ``LABEL_DECISION_SECTIONS``). Each kept record lists, under
        ``other_sections_present``, those of them its raw label populates that
        the record does not already carry. Names only, never content, and after
        the keep test like the two options above.

    :return: List of dictionaries containing only the specified fields
    """
    extracted_records = []
    for record in records:
        extracted_record = {}
        for field in fields:
            keys = field.split(".")
            # print("keys", keys)
            value = record
            try:
                for key in keys:
                    value = value[key]
                if (
                    key not in NEVER_KEYWORD_TRIMMED
                    and not field.endswith("_table")
                    and keywords
                ):
                    value = extract_sentences_with_keywords(value, keywords)
                extracted_record[field] = value
            except KeyError:
                extracted_record[field] = None
        # openFDA files a section's tables separately, under `<section>_table`
        # (dose by renal function, adverse-reaction incidence, ...). Asking for a
        # section returned its prose, which often just says "see Table 1", and
        # dropped the table. Copy the tables of the requested sections from this
        # same record, HTML intact and never keyword-trimmed: sentence trimming
        # would cut a table's rows apart from its header.
        if isinstance(record, dict):
            for field in fields:
                if "." in field or field.endswith("_table"):
                    continue
                table_field = field + "_table"
                if record.get(table_field):
                    extracted_record[table_field] = copy.deepcopy(record[table_field])
        keep = any(extracted_record.values())
        for field in identity_fields or []:
            if field in extracted_record:
                continue
            value = record
            try:
                for key in field.split("."):
                    value = value[key]
                extracted_record[field] = value
            except (KeyError, TypeError):
                extracted_record[field] = None
        if sibling_sections and isinstance(record, dict):
            requested = [f for f in fields if f in sibling_sections]
            if requested and not any(extracted_record.get(f) for f in requested):
                present = []
                for f in requested:
                    for sib in sibling_sections[f]:
                        if sib in requested or sib in present:
                            continue
                        if sib in extracted_record:
                            continue
                        value = record.get(sib)
                        # Trim the sibling the same way the requested section
                        # would have been trimmed, so a keyword-filtered tool
                        # does not get an untrimmed wall of text back.
                        if value and keywords:
                            value = extract_sentences_with_keywords(value, keywords)
                        if value:
                            present.append(sib)
                            extracted_record[sib] = value
                if present:
                    extracted_record["related_sections_present"] = present
        if other_sections and isinstance(record, dict):
            present = [
                s for s in other_sections if s not in extracted_record and record.get(s)
            ]
            if present:
                extracted_record["other_sections_present"] = present
        if keep:
            extracted_records.append(extracted_record)
    return extracted_records


def map_properties_to_openfda_fields(arguments, search_fields):
    """
    Maps the provided arguments to the corresponding openFDA fields based on the search_fields mapping.

    :param arguments: The input arguments containing property names and values.
    :param search_fields: The mapping of property names to openFDA fields.

    :return: A dictionary with openFDA fields and corresponding values.
    """
    mapped_arguments = {}

    for key, value in list(arguments.items()):
        if key in search_fields:
            # print("key in search_fields:", key)
            openfda_fields = search_fields[key]
            if isinstance(openfda_fields, list):
                # Use tuple key to indicate these fields should be OR'd
                mapped_arguments[tuple(openfda_fields)] = value
            else:
                mapped_arguments[openfda_fields] = value
            del arguments[key]
    arguments["search_fields"] = mapped_arguments
    return arguments


# ===== Excipient-match guard =====
#
# `drug_name` on all 77 `FDA_*_by_drug_name` label tools is OR'd across
# `openfda.brand_name`, `openfda.generic_name` and `spl_product_data_elements`.
# The first two are openFDA's *resolved* identity for the record; the third is the
# raw product/ingredient blob, which is there on purpose -- it is the only name
# field on the many SPL records whose `openfda` block openFDA never resolved (see
# tests/unit/test_fda_label_name_match_completeness.py). But the blob also lists
# EXCIPIENTS, so it matches any product that merely CONTAINS the queried
# substance.
#
# Measured live on openFDA drug/label (2026-08-11):
#
#   spl_product_data_elements:"ALBUMINEX"                     ->   3 labels
#     AND _exists_:boxed_warning                              ->   1  (BEIZRAY,
#         a docetaxel product that co-packages Albuminex as an excipient)
#   openfda.brand_name:"ALBUMINEX"                            ->   2  (genuine)
#     AND _exists_:boxed_warning                              ->   0  (the truth:
#         Albuminex, a plasma-derived albumin, has no boxed warning)
#
# So `FDA_get_boxed_warning_info_by_drug_name {"drug_name":"Albuminex"}` returned
# DOCETAXEL's boxed warning -- toxic deaths, neutropenia, hypersensitivity -- as
# if it were the albumin product's: the `_exists_` guard deleted both genuine
# labels (correctly boxed-warning-free) and left only the wrong drug's.
#
# The discriminator is NOT which field matched -- that is not visible per record
# and, for the unresolved records, the blob is the only field that COULD match.
# It is whether the record's own resolved identity CONTRADICTS the query:
#
#   drop a record iff it carries a resolved openFDA name block AND none of its
#   resolved names contains the queried name; keep every record whose openFDA
#   block is empty/unresolved, since it has no resolved identity to contradict
#   the blob match.
#
# Measured with that rule against 100-record samples of
# `spl_product_data_elements:"<name>"` (match / unresolved / contradicted):
#
#   Albuminex        3    2 / 0 / 1   drops BEIZRAY/DOCETAXEL  <- the defect
#   denosumab       25   19 / 6 / 0   recall fix fully preserved
#   aspirin       2223   43 / 57 / 0
#   metformin     1063   44 / 56 / 0
#   warfarin       285   26 / 74 / 0
#   docetaxel       58   32 / 26 / 0
#   Humira           5    3 / 2 / 0
#   Eliquis         14    8 / 6 / 0
#   albumin human  122    3 / 57 / 40  TachoSil/THROMBIN, PROCRIT/ERYTHROPOIETIN
#   polysorbate 80 14275  0 / 55 / 45  Mekinist/TRAMETINIB, ...
#   sodium chloride 20446 2 / 58 / 40  OASIS Tears/GLYCERIN, ...
#
# i.e. zero drops for ordinary drug-name lookups, drops confined to genuine
# excipient contamination.
RESOLVED_IDENTITY_FIELDS = ("brand_name", "generic_name", "substance_name")

# The resolved name fields a `drug_name` search may be OR'd across. Presence of
# one of these ALONGSIDE the ingredient blob is what makes a query ambiguous
# between "product named X" and "product containing X"; a blob-only search
# (FDA_get_drug_names_by_ingredient) is an ingredient lookup by design and is
# left alone.
_RESOLVED_SEARCH_FIELDS = frozenset(
    {"openfda.brand_name", "openfda.generic_name", "openfda.substance_name"}
)

NOT_FOUND_RESPONSE = {"error": {"code": "NOT_FOUND", "message": "No matches found!"}}


def _excipient_guard_term(search_fields):
    """The queried name, when the query is the ambiguous name/ingredient shape.

    Returns ``None`` -- i.e. disarms the guard -- unless some single filter ORs
    the ingredient blob together with at least one resolved openFDA name field.
    That restricts it to the 77 ``FDA_*_by_drug_name`` label tools and leaves
    ``FDA_get_drug_names_by_ingredient`` (blob only) and the two openfda-only
    tools exactly as they were.
    """
    for field, value in (search_fields or {}).items():
        if not isinstance(field, tuple):
            continue
        if "spl_product_data_elements" not in field:
            continue
        if not _RESOLVED_SEARCH_FIELDS.intersection(field):
            continue
        if isinstance(value, str) and value.strip():
            return value
    return None


def _excipient_text_fields(search_fields):
    """The non-name fields the guarded filter searches, i.e. the real match route.

    A row the guard drops matched the query through one of these and NOT through
    a resolved openFDA name -- that is the definition of the drop. Naming them is
    what keeps the caller-facing note true after a broadening stage has replaced
    the field set: the note used to assert ``spl_product_data_elements`` was the
    route unconditionally, which is false for a Stage-B query that also searched
    ``indications_and_usage`` / ``description``.
    """
    for field, value in (search_fields or {}).items():
        if not isinstance(field, tuple):
            continue
        if "spl_product_data_elements" not in field:
            continue
        if not _RESOLVED_SEARCH_FIELDS.intersection(field):
            continue
        if isinstance(value, str) and value.strip():
            return [f for f in field if f not in _RESOLVED_SEARCH_FIELDS]
    return []


def _resolved_identity_text(record):
    """Every name openFDA itself resolved for ``record``, folded and joined.

    Empty when the record's ``openfda`` block is absent or carries none of the
    name fields -- the unresolved-record case, which the caller must KEEP.
    """
    if not isinstance(record, dict):
        return ""
    openfda = record.get("openfda")
    if not isinstance(openfda, dict):
        return ""
    parts = []
    for field in RESOLVED_IDENTITY_FIELDS:
        value = openfda.get(field)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(v) for v in value if v)
    return " ".join(parts).lower()


def _returned_row_identity_text(record):
    """``_resolved_identity_text`` for a row in the shape the CALLER receives.

    ``extract_nested_fields`` flattens ``openfda.brand_name`` & co into top-level
    dotted keys, so the raw-shape reader above returns "" for every returned row
    and would report the whole page as unresolved. Counting on the returned rows
    -- rather than on the pre-limit ``kept`` list -- is what makes the note's
    "N of the returned label(s)" literally checkable against ``results``.
    """
    text = _resolved_identity_text(record)
    if text:
        return text
    if not isinstance(record, dict):
        return ""
    parts = []
    for field in RESOLVED_IDENTITY_FIELDS:
        value = record.get(f"openfda.{field}")
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(v) for v in value if v)
    return " ".join(parts).lower()


def _drop_excipient_matches(records, queried_name):
    """Split ``records`` into (kept, dropped_count) by the rule described above.

    The name test is a case-insensitive SUBSTRING test so combination products
    still pass: "aspirin" matches the generic name
    "ACETAMINOPHEN, ASPIRIN, AND CAFFEINE". A multi-word query additionally
    passes when every one of its words appears, because openFDA punctuates
    combination names ("ACETAMINOPHEN AND CODEINE PHOSPHATE") in ways the phrase
    search itself normalises away -- erring towards keeping, since a wrong drop
    costs recall while a wrong keep is merely the pre-existing behaviour.
    """
    needle = " ".join(str(queried_name or "").lower().split())
    if not needle:
        return list(records), 0
    words = [w for w in needle.split(" ") if w]
    kept = []
    dropped = 0
    for record in records:
        identity = _resolved_identity_text(record)
        if not identity:
            # No resolved identity to contradict the blob match. This is the
            # denosumab recall case (XBRYK, OSPOMYV, BILDYOS ...).
            kept.append(record)
            continue
        if needle in identity or (len(words) > 1 and all(w in identity for w in words)):
            kept.append(record)
            continue
        dropped += 1
    return kept, dropped


def extract_sentences_with_keywords(text_list, keywords):
    """
    Extracts sentences containing any of the specified keywords from the text.

    Parameters
    - text (str): The input text from which to extract sentences.
    - keywords (list): A list of keywords to search for in the text.

    Returns
    - list: A list of sentences containing any of the keywords.
    """
    sentences_with_keywords = []
    for text in text_list:
        # Compile a regular expression pattern for sentence splitting
        sentence_pattern = re.compile(r"(?<=[.!?]) +")
        # Split the text into sentences
        sentences = sentence_pattern.split(text)
        # Initialize a list to hold sentences with keywords

        # Iterate through each sentence
        for sentence in sentences:
            # Check if any of the keywords are present in the sentence
            if any(keyword.lower() in sentence.lower() for keyword in keywords):
                # If a keyword is found, add the sentence to the list
                sentences_with_keywords.append(sentence)

    return "......".join(sentences_with_keywords)


# Fix-47-5: the calls into api.fda.gov were issued with no `timeout=` and
# their bodies decoded with a bare `response.json()`. Both halves fail badly.
# Without a timeout a stalled connection hangs the tool indefinitely, and
# openFDA's CDN serves HTML (not JSON) error pages under load, so the decode
# raised out of the tool and was reported to the caller as
# "Validation error: Expecting value: line 1 column 1 (char 0)" with
# `retriable: false` and the advice "Check parameter types and values" --
# blaming a perfectly good query for the FDA being briefly unavailable, and
# ruling out the one action that would have worked. Both are transport
# failures and are reported as such, in openFDA's own error shape so they
# flow through the same disclosure path as any other upstream error.
_OPENFDA_TIMEOUT = 30


# How many bytes this thread's last openFDA answer had.
_LAST_ANSWER = threading.local()


def _openfda_get(url, timeout=_OPENFDA_TIMEOUT):
    """GET an openFDA URL and decode it, as openFDA-shaped data or error."""
    try:
        response = requests.get(url, timeout=timeout)
    except Exception as exc:
        return {
            "error": {
                "code": "TRANSPORT_ERROR",
                "message": f"Could not reach openFDA ({type(exc).__name__}: {exc})",
            }
        }
    _LAST_ANSWER.size = len(getattr(response, "content", None) or b"")
    try:
        return response.json()
    except Exception:
        return {
            "error": {
                "code": "BAD_JSON",
                "message": (
                    "openFDA returned a non-JSON response "
                    f"(HTTP {getattr(response, 'status_code', 'unknown')})"
                ),
            }
        }


def search_openfda(
    params=None,
    endpoint_url=None,
    api_key=None,
    sort=None,
    limit=5,
    skip=None,
    count=None,
    exists=None,
    return_fields=None,
    exist_option="OR",
    search_keyword_option="AND",
    keywords_filter=True,
    product_clause=None,
    other_sections=None,
):
    # `product_clause`: an extra openFDA filter every query stage must keep (the
    # label tools' route, see `fda_label_routes.route_clause`). It is ANDed onto the first query
    # and re-applied by `_guarded` to each broadening stage, so no stage can
    # answer for another route than the one asked for. `other_sections`: section
    # names each returned row lists under `other_sections_present` when its raw
    # label carries them (see `extract_nested_fields`).
    #
    # Return-field fallback mapping:
    # Some label sections are absent in many Rx labels (e.g., `do_not_use`), but
    # the closest equivalent section exists (e.g., `contraindications`). When a
    # tool requests a sparse section and the query yields NOT_FOUND due to
    # `_exists_` filtering, we can retry using the fallback section and map the
    # content back into the originally requested key in the final output.
    #
    # Extend this mapping as needed. Keys are the primary requested field; values
    # are ordered fallback fields to try.
    RETURN_FIELD_FALLBACKS = {
        "do_not_use": ["contraindications"],
        # OTC-style sections that are frequently absent; for Rx labels, the
        # closest equivalents are typically warnings/precautions or contraindications.
        "ask_doctor": ["warnings_and_precautions", "warnings"],
        "ask_doctor_or_pharmacist": [
            "warnings_and_precautions",
            "drug_interactions",
            "warnings",
        ],
        "stop_use": ["warnings_and_precautions", "warnings"],
        "when_using": ["warnings_and_precautions", "warnings"],
        "warnings_and_cautions": ["warnings_and_precautions", "warnings"],
        # Ingredient fields are frequently missing for Rx injectables; fall back
        # to product elements/description so we return best-effort info.
        "inactive_ingredient": ["spl_product_data_elements", "description"],
        "active_ingredient": ["spl_product_data_elements", "description"],
    }
    # Initialize params if not provided
    if params is None:
        params = {}

    if return_fields == "ALL":
        exists = None

    # Initialize search fields and construct search query
    search_fields = params.get("search_fields", {})
    # Keep an immutable copy for extraction/fallback logic later.
    orig_search_fields = copy.deepcopy(search_fields) if search_fields else {}
    search_query = []
    keywords_list = []
    if search_fields:
        for field, value in search_fields.items():
            if isinstance(field, tuple):
                value = value.replace(" and ", " ")
                value = value.replace(" AND ", " ")
                value = " ".join(value.split())
                group_queries = []
                for sub_field in field:
                    val_for_field = value
                    if sub_field == "openfda.generic_name":
                        val_for_field = val_for_field.upper()
                    group_queries.append(f'{sub_field}:"{val_for_field}"')
                search_query.append(f"({'+OR+'.join(group_queries)})")
                continue

            # Merge multiple continuous black spaces into one and use one '+'
            if keywords_filter and contributes_content_keywords(field):
                keywords_list.extend(value.split())
            if field == "openfda.generic_name":
                value = value.upper()  # all generic names are in uppercase
            value = value.replace(" and ", " ")  # remove 'and' in the search query
            value = value.replace(" AND ", " ")  # remove 'AND' in the search query
            # Quote stripping removed to allow manual quotes and support Special chars
            # value = value.replace('"', "")
            # value = value.replace("'", "")
            value = " ".join(value.split())
            if search_keyword_option == "AND":
                # Use quotes to ensure special characters like '-' are treated as part of the string, not operators
                search_query.append(f'{field}:"{value}"')
            elif search_keyword_option == "OR":
                # Fallback for OR (though rare for name fields) - keep original logic or quote?
                # OR usually implies we want any of the terms.
                # If we use quotes, we treat the whole string as one term.
                # Let's keep original OR logic for now or just force quotes?
                # If user asks for OR, they probably lists distinct items.
                search_query.append(f"{field}:({value.replace(' ', '+OR+')})")
            else:
                print("Invalid search_keyword_option. Please use 'AND' or 'OR'.")
        del params["search_fields"]
    if search_query:
        # Join the per-field clauses with an explicit AND. A bare "+" decodes to a
        # space, and openFDA's Lucene parser defaults to OR between clauses, so
        # every multi-field search returned the UNION of its filters: adding a
        # second filter increased the result count and admitted records matching
        # neither the first field nor, necessarily, having that field at all.
        params["search"] = "+AND+".join(search_query)
        params["search"] = "(" + params["search"] + ")"
        if product_clause:
            params["search"] += "+AND+" + product_clause

    def _normalize_indication_terms(text: str) -> list[str]:
        """Normalize indication text into tokens for term-based search fallback."""
        if not isinstance(text, str):
            return []
        t = text.strip().lower()
        if not t:
            return []
        # Basic normalization
        for ch in ["-", "/", ",", ";", "(", ")", "[", "]", "{", "}", "®", "™"]:
            t = t.replace(ch, " ")
        t = " ".join(t.split())

        # Tokenize
        tokens = [x for x in t.split(" ") if x]

        # Drop common stopwords (keep medical abbreviations)
        stop = {
            "in",
            "with",
            "for",
            "of",
            "and",
            "or",
            "to",
            "the",
            "a",
            "an",
            "on",
            "at",
            "by",
            "from",
            "patients",
            "patient",
            "adult",
            "adults",
        }
        tokens = [x for x in tokens if x not in stop]

        # Expand common abbreviations
        expanded: list[str] = []
        for tok in tokens:
            expanded.append(tok)
            if tok == "mds":
                expanded.extend(["myelodysplastic", "myelodysplastic", "syndrome"])
        # De-dupe while preserving order
        seen = set()
        out = []
        for x in expanded:
            if x in seen:
                continue
            seen.add(x)
            out.append(x)
        return out

    # Validate the presence of at least one of search, count, or sort
    if not (
        params.get("search")
        or params.get("count")
        or params.get("sort")
        or search_fields
    ):
        return {
            "status": "error",
            "error": "You must provide at least one of 'search', 'count', or 'sort' parameters.",
        }

    # Set additional query parameters
    params["limit"] = params.get("limit", limit)
    params["sort"] = params.get("sort", sort)
    params["skip"] = params.get("skip", skip)
    params["count"] = params.get("count", count)
    # The `_exists_:<section>` clause appended below, remembered verbatim so the
    # NOT_FOUND path can re-run the very same query with it removed. That probe
    # is what tells "no such drug" apart from "drug is right, section absent" --
    # two situations that are indistinguishable from the NOT_FOUND alone, and
    # which need opposite advice.
    section_exists_clause = ""
    if exists is not None:
        if isinstance(exists, str):
            exists = [exists]
        if "search" in params:
            if exist_option in ("AND", "OR"):
                joiner = f"+{exist_option}+"
                section_exists_clause = (
                    "+AND+("
                    + joiner.join([f"_exists_:{keyword}" for keyword in exists])
                    + ")"
                )
                params["search"] += section_exists_clause
        else:
            if exist_option == "AND":
                params["search"] = "+AND+".join(
                    [f"_exists_:{keyword}" for keyword in exists]
                )
            elif exist_option == "OR":
                params["search"] = "+OR+".join(
                    [f"_exists_:{keyword}" for keyword in exists]
                )
        # Ensure that at least one of the search fields exists (only if we have any).
        flat_fields = []
        for k in search_fields.keys():
            if isinstance(k, tuple):
                flat_fields.extend(k)
            else:
                flat_fields.append(k)
        if flat_fields:
            params["search"] += (
                "+AND+("
                + "+OR+".join([f"_exists_:{field}" for field in flat_fields])
                + ")"
            )
        # params['search']+="+AND+_exists_:openfda"

    # Construct full query with additional parameters
    query = "&".join(
        [
            f"{key}={urllib.parse.quote(str(value), safe='+')}"
            for key, value in params.items()
            if value is not None
        ]
    )

    def _is_valid_api_key(v):
        if v is None:
            return False
        if not isinstance(v, str):
            return True
        vv = v.strip()
        if not vv:
            return False
        # Avoid common placeholder values that users put into env vars.
        placeholders = {
            "none",
            "null",
            "your_fda_key_here",
            "your_key_here",
        }
        if vv.lower() in placeholders:
            return False
        return True

    # ===== Excipient-match guard (see _drop_excipient_matches) =====
    # Armed only for the ambiguous "name OR ingredient blob" query shape, and
    # applied to EVERY payload this function accepts -- the first response and
    # each broadening/probe re-query alike -- because the broadening stages
    # search the same blob and would otherwise re-admit exactly the rows the
    # first pass rejected. It is a pure local filter: no extra round-trip.
    excipient_term = _excipient_guard_term(orig_search_fields)
    # The fields the caller's own query searches besides the resolved openFDA
    # names. Broadening stages replace this per re-query (see `_run_search`).
    excipient_default_fields = _excipient_text_fields(orig_search_fields)
    # Number of rows the guard removed from the payload currently held in
    # `response_data`. Overwritten, not accumulated, so it always describes the
    # payload actually returned rather than the sum of abandoned attempts.
    excipient_dropped = 0
    # The fields through which the dropped rows actually matched, for the payload
    # currently held. Overwritten per payload for the same reason.
    excipient_matched_via = list(excipient_default_fields)
    # Whether the `meta.total` correction below is EXACT. It is exact only when
    # the page the guard inspected covered the entire result set; otherwise only
    # this page's drops are observable and the corrected number is an upper
    # bound. The note has to say which, because the two differ by 2.3x on a real
    # query ({"drug_name": "albumin human", "limit": 10} reported 37 against a
    # true post-guard total of 16).
    excipient_total_exact = True
    excipient_total_upstream = None
    excipient_total_corrected = None
    excipient_page_rows = 0

    def _guard_excipients(payload, text_fields=None):
        """Drop excipient-only matches from an openFDA payload.

        When that empties the payload it is turned into openFDA's own NOT_FOUND
        shape rather than an empty success, so the existing machinery -- the
        sibling-section retry and the `section_exists_clause` re-probe that
        tells "no such drug" apart from "drug matched, section absent" -- still
        engages. That is what turns the Albuminex query into the honest answer
        (2 labels, no boxed warning, warnings_and_cautions present) instead of a
        dead end.
        """
        nonlocal excipient_dropped, excipient_matched_via
        nonlocal excipient_total_exact, excipient_total_upstream
        nonlocal excipient_total_corrected, excipient_page_rows
        if not excipient_term or not isinstance(payload, dict):
            return payload
        rows = payload.get("results")
        if not isinstance(rows, list) or not rows:
            return payload
        kept, dropped = _drop_excipient_matches(rows, excipient_term)
        excipient_dropped = dropped
        excipient_matched_via = list(text_fields or excipient_default_fields)
        excipient_total_exact = True
        excipient_total_upstream = None
        excipient_total_corrected = None
        excipient_page_rows = len(rows)
        if not dropped:
            return payload
        if not kept:
            return copy.deepcopy(NOT_FOUND_RESPONSE)
        payload = dict(payload)
        payload["results"] = kept
        # Keep `meta.total` describing the answer rather than the raw upstream
        # hit count: reporting "3 labels" for Albuminex when one of them is a
        # docetaxel product is the same misstatement in smaller print.
        #
        # Only THIS page's drops are observable, so the subtraction is exact
        # only when the page held the whole result set; otherwise it is an upper
        # bound. Record which case this is so `_attach_notes` can say so instead
        # of asserting a correctness the number does not have.
        meta = payload.get("meta")
        results_meta = meta.get("results") if isinstance(meta, dict) else None
        if isinstance(results_meta, dict) and isinstance(
            results_meta.get("total"), int
        ):
            total = results_meta["total"]
            skip = results_meta.get("skip") or 0
            excipient_total_upstream = total
            excipient_total_exact = not skip and len(rows) >= total
            results_meta = dict(results_meta)
            results_meta["total"] = max(total - dropped, len(kept))
            excipient_total_corrected = results_meta["total"]
            meta = dict(meta)
            meta["results"] = results_meta
            payload["meta"] = meta
        return payload

    full_url = f"{endpoint_url}?{query}"
    used_api_key = False
    if _is_valid_api_key(api_key):
        full_url += f"&api_key={api_key}"
        used_api_key = True

    response_data = _openfda_get(full_url)

    # If an invalid API key was supplied, retry once without it.
    if (
        used_api_key
        and isinstance(response_data, dict)
        and isinstance(response_data.get("error"), dict)
        and response_data["error"].get("code") == "API_KEY_INVALID"
    ):
        response_data = _openfda_get(f"{endpoint_url}?{query}")
        api_key = None

    # How many labels match, once a page turned out to be past the last of them.
    past_end_total = None
    # The failure met while finding that out. No later stage may answer instead.
    failed_check = None

    def _fetch(search, limit, skip):
        """One openFDA answer to ``search``, everything else as the caller asked."""
        p = {**params, "search": search, "limit": limit, "skip": skip}
        q = "&".join(
            [
                f"{key}={urllib.parse.quote(str(value), safe='+')}"
                for key, value in p.items()
                if value is not None
            ]
        )
        url = f"{endpoint_url}?{q}"
        if _is_valid_api_key(api_key):
            url += f"&api_key={api_key}"
        return _openfda_get(url)

    def _accept(payload, search, limit, text_fields=None):
        """Guard a payload, and turn a page past the last label into an empty page.

        openFDA answers such a page with NOT_FOUND, as it does a search without
        matches. An empty page is not an error, so every stage below takes it
        and no looser stage pages through other labels.
        """
        nonlocal past_end_total, failed_check, excipient_dropped
        skip = params.get("skip")
        if not (skip and is_no_match(payload)) or params.get("count"):
            return _guard_excipients(payload, text_fields=text_fields)
        first = _fetch(search, 1, 0)
        if is_no_match(_guard_excipients(first, text_fields)) and "error" not in first:
            # The guard dropped the one row. Whether it drops the whole first
            # page decides if that page came from this search or a later stage.
            first = _fetch(search, limit, 0)
            if is_no_match(_guard_excipients(first, text_fields)):
                return copy.deepcopy(NOT_FOUND_RESPONSE)
        excipient_dropped = 0
        if is_no_match(first):
            return first
        if "error" not in first:
            try:
                past_end_total = matching_total(first)
            except requests.exceptions.RequestException as exc:
                first = {"error": {"code": "BAD_ANSWER", "message": str(exc)}}
        if "error" in first:
            failed_check = first
            return first
        return {
            "meta": {
                "results": {"skip": skip, "limit": limit, "total": past_end_total}
            },
            "results": [],
        }

    response_data = _accept(response_data, params.get("search"), params.get("limit"))

    # ===== Generic NOT_FOUND fallback engine (applies to all FDADrugLabel tools) =====
    requested_return_fields = return_fields
    applied_return_field_mapping = {}  # primary_field -> fallback_field
    fallback_terms: list[str] = []
    used_generic_fallback = False
    # Fix-20A-1: `used_generic_fallback` was tracked but never surfaced to the
    # caller. Each fallback stage weakens the match in a different way, and
    # the returned payload looked identical to an exact hit, so a caller had
    # no way to tell "this is the drug you asked for" from "this is the
    # closest thing we could find". Record which stage fired so we can attach
    # an honest note.
    fallback_note: str | None = None

    def _all_search_fields_from_orig() -> list[str]:
        out = []
        for k in (orig_search_fields or {}).keys():
            if isinstance(k, tuple):
                out.extend(list(k))
            else:
                out.append(k)
        return out

    def _first_query_text() -> str:
        for v in (orig_search_fields or {}).values():
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    def _normalize_terms(text: str) -> list[str]:
        if not isinstance(text, str):
            return []
        t = text.strip().lower()
        if not t:
            return []
        for ch in ["-", "/", ",", ";", "(", ")", "[", "]", "{", "}", "®", "™"]:
            t = t.replace(ch, " ")
        t = " ".join(t.split())
        toks = [x for x in t.split(" ") if x]
        # Drop very low-signal tokens (numbers / single letters)
        toks = [x for x in toks if not x.isdigit() and len(x) > 1]
        stop = {
            "in",
            "with",
            "for",
            "of",
            "and",
            "or",
            "to",
            "the",
            "a",
            "an",
            "on",
            "at",
            "by",
            "from",
            "patients",
            "patient",
            "adult",
            "adults",
        }
        toks = [x for x in toks if x not in stop]
        expanded = []
        for tok in toks:
            expanded.append(tok)
        seen = set()
        out = []
        for x in expanded:
            if x in seen:
                continue
            seen.add(x)
            out.append(x)
        return out

    def _filter_exists(ex: object, allowed_fields: set[str]) -> list[str] | None:
        if ex is None:
            return None
        ex_list = ex if isinstance(ex, list) else [ex]
        cleaned = []
        for e in ex_list:
            if not isinstance(e, str):
                continue
            if e.startswith("openfda.") and e not in allowed_fields:
                # don't force openfda existence when we are not querying openfda
                continue
            cleaned.append(e)
        return cleaned

    def _guarded(search_str: str, allowed_fields: set[str]) -> str:
        """Re-apply the caller's `_exists_` guard to a broadened search string.

        Every broadening stage builds its query from a different field set, so
        the guard has to be re-appended per stage rather than centrally. Stage C
        used to skip this step, which made it answer a different question --
        "labels mentioning X" rather than "labels mentioning X that have the
        requested section" -- and report that broader query's hit count as the
        answer. Routing all stages through one function is what stops the next
        stage from forgetting it too.
        """
        if product_clause:
            search_str += "+AND+" + product_clause
        ex = _filter_exists(exists, allowed_fields)
        if not ex:
            return search_str
        return search_str + "+AND+(" + "+OR+".join(f"_exists_:{e}" for e in ex) + ")"

    def _run_search(
        search: str,
        limit_override: int | None = None,
        text_fields: list[str] | None = None,
    ) -> dict | None:
        if failed_check:
            return failed_check
        limit = params.get("limit") if limit_override is None else limit_override
        payload = _fetch(search, limit, params.get("skip"))
        return _accept(payload, search, limit, text_fields)

    # Only run fallbacks on NOT_FOUND
    if (
        isinstance(response_data, dict)
        and isinstance(response_data.get("error"), dict)
        and response_data["error"].get("code") == "NOT_FOUND"
        and orig_search_fields
    ):
        orig_fields_flat = set(_all_search_fields_from_orig())
        qtext = _first_query_text()
        fallback_terms = _normalize_terms(qtext)
        is_name_based = bool(
            {"openfda.brand_name", "openfda.generic_name"} & orig_fields_flat
        )
        # The broadening stages below exist to tolerate typos and synonyms in a
        # single lookup term: they OR the terms across several fields and use only
        # the FIRST filter's text. Applied to a query that supplied more than one
        # filter, they silently drop the other filters and re-introduce the union
        # semantics this function is meant to avoid -- so a deliberately narrow
        # two-filter query would come back with thousands of non-matching records
        # instead of the correct empty result. With multiple filters, NOT_FOUND is
        # the right answer.
        is_multi_filter = len(orig_search_fields) > 1

        # Return-field fallback mapping (generic):
        # If NOT_FOUND is likely caused by `_exists_:{primary}` for a requested
        # field, retry using `_exists_:{fallback}` and later map extracted content
        # back into `{primary}`.
        if isinstance(requested_return_fields, list) and isinstance(
            params.get("search"), str
        ):
            search_str = params["search"]
            for primary, fallbacks in RETURN_FIELD_FALLBACKS.items():
                if primary not in requested_return_fields:
                    continue
                if f"_exists_:{primary}" not in search_str:
                    continue
                for fb in fallbacks:
                    swapped = search_str.replace(
                        f"_exists_:{primary}", f"_exists_:{fb}"
                    )
                    tmp = _run_search(swapped)
                    if isinstance(tmp, dict) and "error" not in tmp:
                        response_data = tmp
                        requested_return_fields = [fb]
                        applied_return_field_mapping[primary] = fb
                        used_generic_fallback = True
                        fallback_note = (
                            f"Label section '{primary}' was not present for this "
                            f"product; showing content from the related section "
                            f"'{fb}' instead."
                        )
                        break
                if used_generic_fallback:
                    break

        # Sibling-section stage (PLR vs legacy):
        #
        # Runs only if the mapping above did not already rescue the query, so
        # every tool that has a RETURN_FIELD_FALLBACKS entry keeps its exact
        # previous behaviour. It fires when the ONLY thing standing between the
        # caller and their drug is the `_exists_:<section>` guard: the drug is
        # named exactly right, the label exists, but it is written in the other
        # format. Live example -- KEYTRUDA has neither `warnings` nor
        # `boxed_warning`, so `FDA_get_warnings_by_drug_name` returned
        # "No matches found!" for a drug with pages of warnings under
        # `warnings_and_cautions`.
        #
        # Unlike RETURN_FIELD_FALLBACKS this does NOT rewrite the sibling's
        # content into the requested key. `requested_return_fields` is left
        # alone, so the requested sections still come back exactly as openFDA
        # reports them (null) and the sibling arrives under its own name via
        # `extract_nested_fields(sibling_sections=...)`, with `section_note`
        # explaining the split.
        if (
            not used_generic_fallback
            and isinstance(requested_return_fields, list)
            and isinstance(params.get("search"), str)
        ):
            primaries = [
                f for f in requested_return_fields if f in LABEL_SECTION_SIBLINGS
            ]
            if primaries:
                exists_group = (
                    "(" + "+OR+".join(f"_exists_:{p}" for p in primaries) + ")"
                )
                siblings = []
                for p in primaries:
                    for sib in LABEL_SECTION_SIBLINGS[p]:
                        if sib not in primaries and sib not in siblings:
                            siblings.append(sib)
                if siblings and exists_group in params["search"]:
                    sibling_group = (
                        "(" + "+OR+".join(f"_exists_:{s}" for s in siblings) + ")"
                    )
                    tmp = _run_search(
                        params["search"].replace(exists_group, sibling_group)
                    )
                    if isinstance(tmp, dict) and "error" not in tmp:
                        response_data = tmp
                        used_generic_fallback = True

        # Stage A: phrase -> terms within the same search field(s)
        if (
            not used_generic_fallback
            and not is_multi_filter
            and fallback_terms
            and isinstance(response_data, dict)
            and response_data.get("error", {}).get("code") == "NOT_FOUND"
        ):
            # Use explicit boolean AND between terms to avoid very broad matches.
            term_expr = "+AND+".join(fallback_terms)
            per_field = []
            for f in orig_fields_flat:
                per_field.append(f"{f}:({term_expr})")
            # Respect exists only for fields we are actually using in this stage.
            search_a = _guarded(
                "(" + "+OR+".join(per_field) + ")", set(orig_fields_flat)
            )
            tmp = _run_search(
                search_a, limit_override=max(int(params.get("limit") or 0), 25)
            )
            if isinstance(tmp, dict) and "error" not in tmp:
                response_data = tmp
                used_generic_fallback = True
                fallback_note = (
                    f"No exact phrase match for '{qtext}'; results use a "
                    f"broadened, term-based match in the same field(s) "
                    f"({', '.join(sorted(orig_fields_flat))}) -- verify the "
                    f"returned drug name is the one you intended."
                )

        # Stage B: expand to label-text fields (robust when openfda is empty or name mismatched)
        if (
            not is_multi_filter
            and fallback_terms
            and isinstance(response_data, dict)
            and response_data.get("error", {}).get("code") == "NOT_FOUND"
        ):
            term_expr = "+AND+".join(fallback_terms)
            if is_name_based:
                fields_b = [
                    "spl_product_data_elements",
                    "indications_and_usage",
                    "description",
                ]
            else:
                # Generic expansion for non-name tools
                fields_b = list(orig_fields_flat) + ["clinical_studies"]
            per_field = [f"{f}:({term_expr})" for f in fields_b]
            search_b = _guarded("(" + "+OR+".join(per_field) + ")", set(fields_b))
            tmp = _run_search(
                search_b,
                limit_override=max(int(params.get("limit") or 0), 25),
                # This stage searches MORE than the ingredient blob, so a row the
                # excipient guard drops here may have matched
                # `indications_and_usage` / `description` instead. Hand the real
                # field set to the guard or its note names the wrong route and
                # sends the reader to a field that does not contain the term.
                text_fields=[f for f in fields_b if f not in _RESOLVED_SEARCH_FIELDS],
            )
            if isinstance(tmp, dict) and "error" not in tmp:
                response_data = tmp
                used_generic_fallback = True
                # Fix-20A-1: this stage matches '{qtext}' anywhere in full
                # label-text fields, including ingredient lists -- so a query
                # that is not a product name at all still returns rows. Live
                # example: "magnesium stearate tablet" (an excipient plus a
                # dosage form) returns unrelated products that merely list it,
                # indistinguishable from a real hit. Flag that explicitly,
                # since the field-based fallback above (Stage A) already
                # covers ordinary name/spelling mismatches.
                fallback_note = (
                    f"No product/drug named '{qtext}' matched exactly; "
                    f"results were broadened to full label text (e.g. "
                    f"ingredients, indications, description) and may include "
                    f"unrelated products that merely mention '{qtext}' -- "
                    f"check the returned openfda.brand_name/generic_name "
                    f"before treating this as data about '{qtext}' itself."
                )

        # Stage C: data-driven closest-name candidates (name-based only, single token)
        if (
            is_name_based
            and isinstance(response_data, dict)
            and response_data.get("error", {}).get("code") == "NOT_FOUND"
        ):
            term = qtext.strip().replace('"', " ")
            term = " ".join(term.split())
            if term and (" " not in term):
                try:
                    import difflib
                    from tooluniverse.data.fda_drugs_with_brand_generic_names_for_tool import (
                        drug_list,
                    )

                    def _edit_distance_leq2(a: str, b: str) -> bool:
                        """Fast check for edit distance <= 2 (length-sensitive)."""
                        if a == b:
                            return True
                        la, lb = len(a), len(b)
                        if abs(la - lb) > 2:
                            return False
                        # Simple DP with early exit; strings are short.
                        prev = list(range(lb + 1))
                        for i, ca in enumerate(a, start=1):
                            cur = [i] + [0] * lb
                            row_min = cur[0]
                            for j, cb in enumerate(b, start=1):
                                cost = 0 if ca == cb else 1
                                cur[j] = min(
                                    prev[j] + 1,  # deletion
                                    cur[j - 1] + 1,  # insertion
                                    prev[j - 1] + cost,  # substitution
                                )
                                if cur[j] < row_min:
                                    row_min = cur[j]
                            if row_min > 2:
                                return False
                            prev = cur
                        return prev[lb] <= 2

                    t_upper = term.upper()
                    t0 = t_upper[:1]
                    filtered = []
                    candidate_set = set()
                    for item in drug_list:
                        b = item.get("brand_name")
                        g = item.get("generic_name")
                        for cand in [b, g]:
                            if not isinstance(cand, str) or not cand:
                                continue
                            cu = cand.upper()
                            if cu[:1] != t0:
                                continue
                            if abs(len(cu) - len(t_upper)) > 2:
                                continue
                            candidate_set.add(cu)
                    filtered = list(candidate_set)
                    # Keep cutoff moderate; we use edit-distance <=2 as the
                    # strong guard against wrong-drug matches.
                    matches = difflib.get_close_matches(
                        t_upper, filtered, n=5, cutoff=0.8
                    )
                    if matches:
                        # Guard against wrong-drug matches: only accept very close
                        # candidates by edit distance (<=2).
                        near = [
                            m for m in set(matches) if _edit_distance_leq2(t_upper, m)
                        ]
                        if not near:
                            raise RuntimeError(
                                "No close-enough match after edit-distance filter"
                            )
                        near_sorted = sorted(set(near))
                        per_field = [
                            f'spl_product_data_elements:"{m}"' for m in near_sorted
                        ]
                        # This stage used to skip `_guarded`, which is what made
                        # it answer a broader question than the caller asked and
                        # report that query's hit count as the answer: codeine
                        # came back with meta.total=533 when only 524 labels in
                        # all of openFDA have a `pharmacogenomics` section.
                        search_c = _guarded(
                            "(" + "+OR+".join(per_field) + ")",
                            {"spl_product_data_elements"},
                        )
                        tmp = _run_search(
                            search_c,
                            limit_override=max(int(params.get("limit") or 0), 25),
                        )
                        if isinstance(tmp, dict) and "error" not in tmp:
                            response_data = tmp
                            used_generic_fallback = True
                            # A candidate equal to the input except for case is
                            # not a spelling suggestion -- it is proof the name
                            # was already correct, so saying "no drug named X was
                            # found" sends the reader to fix a spelling that was
                            # never wrong.
                            if t_upper in near_sorted:
                                fallback_note = (
                                    f"'{term}' matched on the product data "
                                    f"elements (ingredient) field rather than on "
                                    f"brand/generic name, so results may include "
                                    f"combination products that merely contain "
                                    f"it -- check openfda.brand_name/"
                                    f"openfda.generic_name on each row."
                                )
                            else:
                                misspelled = [m for m in near_sorted if m != t_upper]
                                fallback_note = (
                                    f"No drug named '{term}' was found; showing "
                                    f"the closest-spelling candidate(s) "
                                    f"({', '.join(misspelled)}) instead -- "
                                    f"verify the returned drug name matches what "
                                    f"you intended."
                                )
                except Exception:
                    pass

        if failed_check:
            response_data = failed_check

    def _excipient_total_sentence():
        """State what the guard did to ``meta.total`` -- and how far to trust it.

        The subtraction only ever sees the rows on the page it was handed, so on
        a result set that spans pages the corrected number is an UPPER BOUND, not
        a count. Asserting "reduced accordingly" in that case is the same class
        of over-claim the guard exists to remove, one level up: measured live,
        ``{"drug_name": "albumin human", "limit": 10}`` reported meta.total 37
        against a true post-guard total of 16.
        """
        if excipient_total_corrected is None:
            # openFDA sent no usable `meta.results.total`; nothing was corrected,
            # so nothing may be claimed about it.
            return ""
        if excipient_total_exact:
            return (
                f" meta.total was reduced accordingly, to {excipient_total_corrected}."
            )
        return (
            f" meta.total ({excipient_total_corrected}) was reduced by the "
            f"{excipient_dropped} drop(s) visible on THIS page only -- openFDA "
            f"reported {excipient_total_upstream} hit(s) and this page carried "
            f"{excipient_page_rows} row(s), so the rest of the result set was "
            f"never inspected. Treat meta.total as an UPPER BOUND on the "
            f"post-filter total, not an exact count; raise 'limit' until the "
            f"whole result set fits on one page to get an exact number."
        )

    def _attach_notes(out):
        """Put every caveat under the existing ``note`` key, none overwriting another."""
        parts = []
        if past_end_total is not None:
            parts.append(
                past_end_note("skip", params["skip"], past_end_total, "labels")
            )
        if fallback_note:
            parts.append(fallback_note)
        # The fields the guarded query actually searched. Naming them, rather
        # than hard-coding `spl_product_data_elements`, is what keeps this true
        # after a broadening stage: `FDA_get_child_safety_info_by_drug_name
        # {"drug_name": "minocycline"}` searches indications_and_usage and
        # description as well, and none of its returned rows contains
        # "minocycline" in the ingredient blob the old wording named.
        route = ", ".join(excipient_matched_via or ["spl_product_data_elements"])
        if excipient_dropped:
            parts.append(
                f"{excipient_dropped} label(s) matched '{excipient_term}' only "
                f"through the label text searched ({route}) -- not through a "
                f"resolved product name -- while their own openFDA brand / "
                f"generic / substance names identify a DIFFERENT product -- a "
                f"combination or co-packaged product that merely contains "
                f"'{excipient_term}' as an ingredient. Those rows were dropped."
                + _excipient_total_sentence()
            )
        # State the limit of the guard, but only once it has actually caught
        # contamination on this query: a row whose openFDA block is empty has no
        # resolved identity, so the guard could not test it and it may still be
        # an unrelated product. Claiming the answer "describes <term> itself"
        # here would be false precisely when it matters -- a `minocycline`
        # lookup whose surviving rows are all zinc gluconate lozenges.
        #
        # Gated on `excipient_dropped` because an unresolved openFDA block is
        # the NORMAL shape for a large minority of genuine labels: 6 of the 25
        # real denosumab products have one. Warning whenever any unresolved row
        # is returned would fire on nearly every clean lookup and train the
        # reader to skip the note, which is how the caveat stops being read on
        # the queries that need it.
        #
        # Counted over the rows in THIS payload, not over the guard's pre-limit
        # `kept` list: `extracted_results` is truncated by the caller's `limit`
        # after the guard runs, so the pre-limit count produced sentences like
        # "12 of the returned label(s)" on a response holding 3. The phrase says
        # "of the returned label(s)", so it has to be counted on them.
        excipient_unchecked = 0
        if excipient_dropped:
            returned_rows = out.get("results")
            if isinstance(returned_rows, list):
                excipient_unchecked = sum(
                    1 for r in returned_rows if not _returned_row_identity_text(r)
                )
        if excipient_dropped and excipient_unchecked:
            parts.append(
                f"{excipient_unchecked} of the {len(out.get('results') or [])} "
                f"returned label(s) carry an "
                f"empty/unresolved openFDA name block, so the check above "
                f"could NOT be applied to them: they are kept because an "
                f"unresolved block is also how genuine products of "
                f"'{excipient_term}' appear, but a kept row may still be an "
                f"unrelated product that merely lists '{excipient_term}' among "
                f"its ingredients. Read {route} on each such "
                f"row before treating it as data about '{excipient_term}'."
            )
        # Fix-R44: disclose an `_exists_` guard that is a plumbing artifact
        # rather than a semantic filter.
        #
        # `exists` defaults to the tool's RETURN fields. For a section tool that
        # is exactly right -- you asked for `pharmacokinetics`, and a label
        # without one has nothing to give you. For the tools whose return fields
        # are the openFDA identity block, it is not: those labels DO match the
        # caller's search, they merely lack a resolved `openfda` block, and they
        # are removed with nothing said. `meta.total` is documented as openFDA's
        # upstream hit count, which makes the omission invisible -- the guard is
        # applied server-side, so the reduced number arrives already looking
        # like the total.
        #
        # Measured live 2026-08-12 (`search=...&limit=1`, `meta.results.total`):
        #   boxed_warning:"torsades de pointes"                    273 -> 104
        #   adverse_reactions:"keratoacanthoma"                      4 ->   2
        # The keratoacanthoma case is the one that shows why it matters: the two
        # dropped labels are not duplicates of the two kept BRAF inhibitors, one
        # is muromonab-CD3, a different drug class entirely.
        #
        # Gated to identity-only guards so the section tools, where the guard is
        # the right behaviour, stay quiet.
        # `exists` was already normalized to a list above, and
        # `section_exists_clause` records whether the guard was actually
        # appended -- it stays empty when `exist_option` is neither AND nor OR,
        # where claiming a restriction would describe a clause that never ran.
        guard_fields = exists or []
        if (
            section_exists_clause
            and guard_fields
            and all(f.startswith("openfda.") for f in guard_fields)
        ):
            parts.append(
                f"Results are restricted to labels carrying at least one of "
                f"{', '.join(guard_fields)}, because this tool reports those "
                f"fields. Labels that match your search but whose openFDA name "
                f"block is unresolved are excluded, and meta.total is the count "
                f"AFTER that restriction -- so it is not the number of labels "
                f"matching your search terms alone. The excluded labels are "
                f"real products, not duplicates. To see the unrestricted count, "
                f"query openFDA directly without the _exists_ clause, or use a "
                f"tool that returns the label section itself."
            )
        if parts:
            out["note"] = " ".join(parts)
        return out

    if isinstance(response_data, dict) and "error" in response_data:
        # When no results are found, return a helpful suggestion instead of None.
        err = response_data.get("error") if isinstance(response_data, dict) else None
        code = err.get("code") if isinstance(err, dict) else None
        if code == "NOT_FOUND":
            orig_fields_flat = set(_all_search_fields_from_orig())
            query_text = _first_query_text()
            is_abbrev_like = (
                isinstance(query_text, str)
                and len(query_text.strip()) <= 6
                and any(ch.isdigit() for ch in query_text)
            )
            name_based = bool(
                {"openfda.brand_name", "openfda.generic_name"} & orig_fields_flat
            )
            # Fix-R44: the first RETURN field was taken to be the label section
            # that came up empty. That holds for the section-retrieval tools
            # (return_fields ["pharmacokinetics"]) but not for the tools that
            # return a drug's identity: FDA_get_drug_names_by_boxed_warning
            # returns ["openfda.brand_name", "openfda.generic_name"] and
            # SEARCHES `boxed_warning`, so a miss was explained as
            # "This label section ('openfda.brand_name') is absent from most FDA
            # labels" -- naming a field the caller never asked about, and one
            # that is an identity field present on most labels rather than a
            # section at all. `openfda.*` entries are excluded so the message
            # falls through to naming what was actually searched.
            section = None
            if isinstance(requested_return_fields, list) and requested_return_fields:
                candidate = requested_return_fields[0]
                if isinstance(candidate, str) and not candidate.startswith("openfda."):
                    section = candidate

            # Re-run the caller's own query with the `_exists_:<section>` guard
            # removed. A hit means the drug name was never the problem -- the
            # section simply does not exist on any of its labels -- and spelling
            # advice would send the reader to fix something that is not broken.
            section_hits = 0
            sections_present = []
            probe = None
            if section and section_exists_clause:
                probe = _run_search(
                    params["search"].replace(section_exists_clause, ""),
                    limit_override=5,
                )
                if isinstance(probe, dict) and "error" not in probe:
                    section_hits = (
                        probe.get("meta", {}).get("results", {}).get("total") or 0
                    )
                    for row in probe.get("results") or []:
                        if not isinstance(row, dict):
                            continue
                        for key in LABEL_SECTION_TOOLS:
                            # Truthiness, not key membership: openFDA can report a
                            # section as explicitly null, and pointing the caller
                            # at an empty section would repeat the very mistake
                            # this message exists to correct.
                            if row.get(key) and key not in sections_present:
                                sections_present.append(key)

            # Hand over the corresponding sections the probe already fetched,
            # rather than an empty result a caller rarely recovers from.
            redirected = _redirect_to_neighbour_sections(section, probe, params)
            if redirected:
                return redirected

            suggestion = _build_not_found_suggestion(
                query_text=query_text,
                section=section,
                section_hits=section_hits,
                sections_present=sections_present,
                is_abbrev_like=is_abbrev_like,
                name_based=name_based,
                searched_fields=sorted(orig_fields_flat),
            )
        # Fix-47-1: every openFDA error *other* than NOT_FOUND used to fall
        # off the end of this branch as a bare `None`, which the CLI renders
        # as `{"result": null}`. On the 157 tools that reach openFDA through
        # this function that is not a harmless empty answer -- it is a
        # clinical claim manufactured from a transport failure. Confirmed
        # live against api.fda.gov/drug/label.json on 2026-08-13: adding one
        # undeclared query parameter to an otherwise correct tramadol search
        # is answered by openFDA with HTTP 400
        # `{"error":{"code":"BAD_REQUEST","message":"Invalid parameter:
        # section"}}`, and
        # `FDA_get_boxed_warning_info_by_drug_name {"drug_name":"tramadol",
        # "section":"boxed"}` returned `{"result": null}` -- indistinguishable
        # from "tramadol has no boxed warning", for a drug whose label carries
        # one. openFDA reports BAD_REQUEST, OVER_RATE_LIMIT (its anonymous
        # tier is ~40 req/min, so a busy session hits this routinely),
        # SERVER_ERROR and API_KEY_INVALID the same way, so all of them were
        # being converted into the same false negative.
        #
        # The upstream error is reported instead, in the same shape the
        # NOT_FOUND branch above already returns -- one shared envelope below,
        # so the two cannot drift apart -- and callers that read
        # `status`/`results`/`meta` keep working while a null section can no
        # longer be confused with a failed request. `results` stays empty and
        # `total` stays 0 rather than being omitted: a consumer that indexes
        # into them gets an empty set, not a KeyError.
        else:
            suggestion = _build_request_error_suggestion(err)
        return {
            "status": "error",
            "error": err,
            "suggestion": suggestion,
            "meta": {
                "skip": params.get("skip", 0) or 0,
                "limit": params.get("limit", 0) or 0,
                "total": 0,
            },
            "results": [],
            "result_count": 0,
            "duplicates_removed": 0,
        }

    # Extract meta information
    meta_info = response_data.get("meta", {})
    meta_info = meta_info.get("results", {})
    # The NOT_FOUND fallback engine above re-queries with an internal
    # `limit_override` (floored at 25) to get enough candidates to rank/dedupe,
    # then truncates `extracted_results` back down to the caller's requested
    # limit. Without this, `meta.limit` would leak that internal retry value
    # (e.g. 25) even though only the caller's requested number of results
    # (e.g. 1) is actually returned in `results`.
    if meta_info:
        meta_info = dict(meta_info)
        if params.get("limit") is not None:
            meta_info["limit"] = params.get("limit")
        if params.get("skip") is not None:
            meta_info["skip"] = params.get("skip")

    # Extract results and return only the specified return fields
    results = response_data.get("results", [])
    if return_fields == "ALL":
        # Whole labels skip the projection below, and with it the cut back to
        # the caller's limit, so a fallback's larger candidate page (at least
        # 25) came back in full while `meta.limit` above said otherwise.
        try:
            caller_limit = int(params.get("limit") or 0)
        except (TypeError, ValueError):
            caller_limit = 0
        if caller_limit > 0:
            results = results[:caller_limit]
        return _attach_notes(
            {
                "meta": meta_info,
                "results": results,
                "result_count": len(results),
                "duplicates_removed": 0,
            }
        )
    # If count parameter is used, return results directly (count API format)
    if params.get("count") or count:
        return _attach_notes(
            {
                "meta": meta_info,
                "results": results,
                "result_count": len(results),
                "duplicates_removed": 0,
            }
        )
    flat_keys = []
    # Use original search_fields for consistent output schema even when we fell
    # back to broad text search.
    for k in orig_search_fields.keys():
        if isinstance(k, tuple):
            flat_keys.extend(k)
        else:
            flat_keys.append(k)
    required_fields = flat_keys + requested_return_fields
    # If the tool expects openfda names, include stable IDs in case openfda is empty.
    if isinstance(requested_return_fields, list) and any(
        x in {"openfda.brand_name", "openfda.generic_name"}
        for x in requested_return_fields
    ):
        required_fields.extend(["set_id", "id"])
    # Identity fallback: many SPL records carry an empty `openfda` block, so
    # `openfda.brand_name` / `openfda.generic_name` come back null -- yet the
    # fallback notes tell the caller to check exactly those fields to confirm
    # which product a row describes. `spl_product_data_elements` is populated on
    # those records (e.g. "Ethyol amifostine AMIFOSTINE AMIFOSTINE") and makes
    # that check possible. It is added as an identity field so it can never
    # change which records are kept.
    identity_fields = []
    # WHEN the label was written. Every openFDA label carries it -- 500 of 500
    # in a sample, spread over 2017 to 2026 -- and 150 of the 152 tools in
    # this family dropped it; the two that keep it exist for nothing else. So
    # a warnings or dosage answer came back with no way to tell a label
    # revised last month from one last touched in 2017, and the two read
    # identically. Unconditional, because the date is a property of every
    # label and not of what the tool asked for, and an identity field because
    # it must not join the `_exists_` guard.
    identity_fields.append("effective_time")
    if (
        any(
            x in {"openfda.brand_name", "openfda.generic_name"} for x in required_fields
        )
        and "spl_product_data_elements" not in required_fields
    ):
        identity_fields.append("spl_product_data_elements")
    # The route travels with every label as identity, so a caller can tell an
    # oral label from an injectable one, and the default label window can say
    # which routes the labels it left out cover.
    if any(
        x in {"openfda.brand_name", "openfda.generic_name"} for x in required_fields
    ):
        identity_fields.append("openfda.route")
    # The structured pharmacologic class, for the tools that are about
    # mechanism or pharmacology. `nui` is the classes' own identifier, so a
    # caller can join on it instead of string-matching a label. These go in as
    # IDENTITY fields and not as return_fields: `exists` defaults to
    # `return_fields`, so adding one there would extend the `_exists_` guard
    # and restrict the answer to labels that carry a class -- changing which
    # labels come back, not just what each row says. An identity field is
    # copied after the keep test and can never change that set.
    pharmacology = set(requested_return_fields or [])
    for key, value in (orig_search_fields or {}).items():
        pharmacology.update(key if isinstance(key, tuple) else (key,))
        pharmacology.update(value if isinstance(value, (list, tuple)) else (value,))
    if pharmacology & PHARMACOLOGY_SECTIONS:
        identity_fields.extend(
            [
                "openfda.pharm_class_moa",
                "openfda.pharm_class_epc",
                "openfda.pharm_class_cs",
                "openfda.nui",
            ]
        )
    # PLR-vs-legacy sibling annotation. Only armed when the tool actually asks
    # for one of the interchangeable safety sections, so no other FDADrugLabel
    # tool changes shape.
    sibling_map = (
        {
            f: LABEL_SECTION_SIBLINGS[f]
            for f in requested_return_fields
            if f in LABEL_SECTION_SIBLINGS
        }
        if isinstance(requested_return_fields, list)
        else {}
    )
    extracted_results = extract_nested_fields(
        results,
        required_fields,
        keywords_list,
        identity_fields=identity_fields,
        sibling_sections=sibling_map or None,
        other_sections=other_sections,
    )

    # Apply return-field mapping after extraction (generic)
    if applied_return_field_mapping:
        for r in extracted_results:
            for primary, fb in applied_return_field_mapping.items():
                r[primary] = r.pop(fb, None)

    # `meta` mirrors openFDA's own numbers and is left untouched, so `meta.total`
    # is the UPSTREAM pre-deduplication hit count and does not describe the list
    # below it. `result_count` / `duplicates_removed` are added so the two can be
    # reconciled.
    duplicates_removed = 0
    deduplicated = False

    # General dedupe + rank (helps any fallback avoid garbage top-N).
    if extracted_results and fallback_terms:

        def _first_str(v):
            if isinstance(v, list) and v:
                return v[0]
            return v if isinstance(v, str) else None

        def _score(r):
            score = 0
            # Prefer having openfda names when present
            if _first_str(r.get("openfda.brand_name")):
                score += 6
            if _first_str(r.get("openfda.generic_name")):
                score += 4
            # Prefer term coverage in high-signal fields
            txt = (
                _first_str(r.get("spl_product_data_elements"))
                or _first_str(r.get("indications_and_usage"))
                or ""
            )
            txt_l = txt.lower()
            hit = 0
            for t in fallback_terms[:12]:
                if t and t in txt_l:
                    hit += 1
            score += hit
            if hit == min(len(fallback_terms), 6):
                score += 3
            return score

        def _content_fingerprint(r):
            """Stable hash of everything a record actually carries.

            The previous fallback key was `brand_name + "|" + generic_name`.
            These tools request neither `set_id` nor `id`, and many SPL records
            have an empty `openfda` block, so every such record hashed to the
            single key "|" and genuinely distinct labels were destroyed (e.g.
            'amifostine' collapsed four distinct labels -- including the branded
            Ethyol one -- into one row while meta.total still said 4).
            Hashing the returned content instead means byte-identical records
            still collapse but different ones survive. `set_id` / `id` are
            excluded because they are used as the primary key above; including
            them here would make every record unique.
            """
            payload = {k: v for k, v in r.items() if k not in ("set_id", "id")}
            blob = json.dumps(payload, sort_keys=True, default=str)
            return hashlib.md5(blob.encode("utf-8")).hexdigest()

        dedup = {}
        for r in extracted_results:
            key = (
                _first_str(r.get("set_id"))
                or _first_str(r.get("id"))
                or (
                    (_first_str(r.get("openfda.brand_name")) or "")
                    + "|"
                    + (_first_str(r.get("openfda.generic_name")) or "")
                    + "|"
                    + _content_fingerprint(r)
                )
            )
            s = _score(r)
            prev = dedup.get(key)
            if prev is None or s > prev[0]:
                dedup[key] = (s, r)
        ranked = sorted(dedup.values(), key=lambda x: x[0], reverse=True)
        duplicates_removed = len(extracted_results) - len(ranked)
        deduplicated = True
        extracted_results = [r for _, r in ranked]
        try:
            user_limit_final = int(params.get("limit") or 0)
        except Exception:
            user_limit_final = 0
        if user_limit_final:
            extracted_results = extracted_results[:user_limit_final]

    out = _attach_notes(
        {
            "meta": meta_info,
            "results": extracted_results,
            "result_count": len(extracted_results),
            "duplicates_removed": duplicates_removed,
        }
    )
    if deduplicated:
        # Two caveats in one payload must not contradict each other. When the
        # excipient guard has already rewritten `meta.total`, calling it "the
        # upstream hit count before local processing" is false -- and it is
        # false in exactly the payload that also carries the guard's own note
        # saying the number WAS changed. Say which of the two it is.
        if excipient_dropped and excipient_total_corrected is not None:
            total_clause = (
                f"meta.total ({meta_info.get('total')}) is openFDA's hit count "
                f"ALREADY reduced by the {excipient_dropped} excipient-only "
                f"row(s) described in 'note' above -- it is not the raw upstream "
                f"count (openFDA reported {excipient_total_upstream}); "
            )
        else:
            total_clause = (
                f"meta.total ({meta_info.get('total')}) is openFDA's upstream hit "
                f"count before local processing; "
            )
        out["dedup_note"] = (
            f"{total_clause}'results' holds {len(extracted_results)} "
            f"row(s) after {duplicates_removed} byte-identical duplicate label(s) "
            f"were dropped and the caller's limit was applied. Deduplication runs "
            f"per request on the records fetched for that request, so paging with "
            f"'skip' deduplicates each page independently and consecutive pages "
            f"may overlap or omit records; do not sum result_count across pages."
        )
    section_note = _build_section_note(sibling_map, extracted_results)
    if section_note:
        out["section_note"] = section_note
    return out


def _tools_for_sections(sections):
    """Name the ToolUniverse tool that returns each section, order-preserving."""
    tools = []
    for section in sections:
        tool = LABEL_SECTION_TOOLS.get(section)
        if tool and tool not in tools:
            tools.append(tool)
    return tools


def _build_request_error_suggestion(err):
    """Explain an openFDA failure that is not a NOT_FOUND, and say what to do.

    The point of the message is to make it impossible to read the failure as
    an answer about the drug, so each branch says explicitly that nothing was
    learned about the drug, then names the concrete next step.
    """
    err = err if isinstance(err, dict) else {}
    code = err.get("code")
    message = err.get("message") or "openFDA returned an error."

    if code == "BAD_REQUEST":
        # openFDA already names the offending key verbatim in `message`
        # ("Invalid parameter: section"), and that name is the whole
        # diagnosis, so quoting it is enough. An earlier draft also listed the
        # parameters that WERE accepted, which actively misled: by this point
        # `params` holds openFDA's own transport keys (limit/skip/sort/count,
        # supplied by the tool rather than by the caller), so the list named
        # things the caller had never sent.
        return (
            f"openFDA rejected the request: {message}. An unrecognized query "
            "parameter is sent to openFDA verbatim and fails the whole "
            "request, so this is a problem with the call, NOT a statement "
            "about the drug -- nothing was retrieved, and no conclusion about "
            "the drug's label may be drawn from it. Re-run without the "
            "rejected parameter."
        )
    if code == "OVER_RATE_LIMIT":
        return (
            f"openFDA rate-limited the request: {message}. openFDA's anonymous "
            "tier allows roughly 40 requests/minute; this request was refused "
            "before reaching the data, so nothing is known about the drug. "
            "Retry after a pause, or set FDA_API_KEY (see "
            "https://open.fda.gov/apis/authentication/) to raise the limit."
        )
    return (
        f"openFDA returned an error ({code or 'unknown'}): {message}. The "
        "request failed, so this result says nothing about the drug or the "
        "label section requested. Retry; if it persists, check "
        "https://open.fda.gov/ for service status."
    )


# For each section a tool reads, the sections that hold the same kind of content
# on the OTHER label format, most relevant first. openFDA files content by label
# format (PLR versus legacy/OTC), not by drug, so a tool that reads one section
# finds nothing on a label written in the other format: `teratogenic_effects`
# and `risks` are legacy/OTC fields, while a PLR label keeps that content in
# `pregnancy`, `use_in_specific_populations` and `warnings_and_cautions`.
# Ordered by relevance on purpose -- an alphabetical cut would put `abuse` and
# `animal_pharmacology_and_or_toxicology` ahead of `warnings_and_cautions`.
NEIGHBOUR_SECTIONS = {
    "risks": [
        "warnings_and_cautions",
        "warnings",
        "boxed_warning",
        "use_in_specific_populations",
        "pregnancy",
        "nursing_mothers",
    ],
    "summary_of_safety_and_effectiveness": [
        "warnings_and_cautions",
        "warnings",
        "boxed_warning",
        "adverse_reactions",
        "indications_and_usage",
    ],
    "when_using": [
        "warnings_and_cautions",
        "warnings",
        "precautions",
        "do_not_use",
        "adverse_reactions",
    ],
    "instructions_for_use": [
        "dosage_and_administration",
        "information_for_patients",
        "how_supplied",
        "dosage_forms_and_strengths",
    ],
    "ask_doctor": [
        "warnings_and_cautions",
        "precautions",
        "contraindications",
        "drug_interactions",
        "warnings",
    ],
    "ask_doctor_or_pharmacist": [
        "drug_interactions",
        "warnings_and_cautions",
        "precautions",
        "warnings",
    ],
    "teratogenic_effects": [
        "pregnancy",
        "use_in_specific_populations",
        "pregnancy_or_breast_feeding",
        "warnings_and_cautions",
    ],
    "nonteratogenic_effects": [
        "pregnancy",
        "use_in_specific_populations",
        "pregnancy_or_breast_feeding",
    ],
    "pregnancy_or_breast_feeding": [
        "pregnancy",
        "nursing_mothers",
        "use_in_specific_populations",
        "teratogenic_effects",
    ],
    "pregnancy": [
        "use_in_specific_populations",
        "pregnancy_or_breast_feeding",
        "teratogenic_effects",
        "nursing_mothers",
    ],
    "nursing_mothers": [
        "use_in_specific_populations",
        "pregnancy_or_breast_feeding",
        "pregnancy",
    ],
    "pediatric_use": [
        "use_in_specific_populations",
        "dosage_and_administration",
        "warnings_and_cautions",
        "keep_out_of_reach_of_children",
    ],
    "geriatric_use": [
        "use_in_specific_populations",
        "dosage_and_administration",
        "clinical_pharmacology",
    ],
    "use_in_specific_populations": [
        "pregnancy",
        "nursing_mothers",
        "pediatric_use",
        "geriatric_use",
        "pregnancy_or_breast_feeding",
    ],
    "pharmacokinetics": [
        "clinical_pharmacology",
        "drug_interactions",
        "use_in_specific_populations",
    ],
    "stop_use": [
        "warnings_and_cautions",
        "warnings",
        "adverse_reactions",
        "precautions",
    ],
    "laboratory_tests": [
        "warnings_and_cautions",
        "precautions",
        "clinical_pharmacology",
        "drug_and_or_laboratory_test_interactions",
    ],
    "drug_and_or_laboratory_test_interactions": [
        "drug_interactions",
        "precautions",
        "laboratory_tests",
        "clinical_pharmacology",
    ],
    "spl_medguide": [
        "information_for_patients",
        "dosage_and_administration",
        "warnings_and_cautions",
    ],
    "patient_medication_information": [
        "information_for_patients",
        "spl_medguide",
        "dosage_and_administration",
    ],
    "dosage_forms_and_strengths": [
        "how_supplied",
        "dosage_and_administration",
        "description",
    ],
    "purpose": ["indications_and_usage"],
    "references": ["clinical_studies"],
}


def _redirect_to_neighbour_sections(section, probe, params):
    """Return the same label's corresponding sections instead of an empty result.

    `probe` is the query the NOT_FOUND branch already ran with the
    `_exists_:<section>` guard removed, so it holds the drug's full label records
    and this costs no extra request. Only sections that are present and
    non-empty on those records are returned, under their own names; nothing is
    relabelled as the requested section. Returns None to fall back to the
    existing NOT_FOUND response whenever there is nothing to hand over, and
    never raises -- it may only add content, never break a call.
    """
    try:
        neighbours = NEIGHBOUR_SECTIONS.get(section)
        if not neighbours or not isinstance(probe, dict) or probe.get("error"):
            return None
        rows = probe.get("results")
        if not isinstance(rows, list):
            return None
        try:
            limit = int(params.get("limit") or 0)
        except (TypeError, ValueError):
            limit = 0
        records, returned = [], []
        for row in rows:
            if not isinstance(row, dict):
                continue
            content = {key: row[key] for key in neighbours if row.get(key)}
            if not content:
                continue
            for key in neighbours:
                if key in content and key not in returned:
                    returned.append(key)
            openfda = row.get("openfda") if isinstance(row.get("openfda"), dict) else {}
            content["openfda.brand_name"] = openfda.get("brand_name")
            content["openfda.generic_name"] = openfda.get("generic_name")
            content["openfda.route"] = openfda.get("route")
            records.append(content)
        if not records:
            return None
        if limit > 0:
            records = records[:limit]
        return {
            "status": "redirected",
            "requested_section": section,
            "returned_sections": returned,
            "meta": {
                "skip": params.get("skip", 0) or 0,
                "limit": params.get("limit", 0) or 0,
                "total": len(records),
            },
            "results": records,
            "result_count": len(records),
            "duplicates_removed": 0,
            "note": (
                f"This drug's label has no '{section}' section. openFDA files this kind "
                f"of content under different section names depending on the label's "
                f"FORMAT (PLR versus legacy/OTC), not the drug, so the empty result was "
                f"not evidence that the information is missing. Returned instead: the "
                f"sections of the same label that hold that kind of content -- "
                f"{', '.join(returned)}. These are NOT the '{section}' section; they are "
                f"the label's own text under their own names. Check the brand, generic "
                f"name and route on each record before relying on it, and judge whether "
                f"it answers the question."
            ),
        }
    except Exception:
        return None


def _build_not_found_suggestion(
    query_text,
    section,
    section_hits,
    sections_present,
    is_abbrev_like,
    name_based,
    searched_fields=(),
):
    """Advise the caller after a NOT_FOUND, based on WHY it was empty.

    ``section_hits`` is the number of labels the drug name matched once the
    ``_exists_:<section>`` guard was lifted. When it is non-zero the name was
    never the problem and the requested section simply does not exist for that
    drug -- advising a spelling check there sends the reader to fix something
    that is not broken, and an empty answer on a section like
    ``pharmacogenomics`` reads as "no concern" when the concern is merely filed
    elsewhere on the label.
    """
    if section_hits:
        hint = (
            f"The name '{query_text}' is spelled correctly -- it matches "
            f"{section_hits} openFDA label(s). What is missing is the "
            f"'{section}' SECTION: none of those labels carries one, so "
            f"there is nothing for this tool to return. Absence of the "
            f"section is NOT evidence that the drug has no '{section}' "
            f"concern -- FDA frequently files that content under a "
            f"different section of the same label."
        )
        if sections_present:
            hint += (
                f" Labels sampled for this drug DO carry: "
                f"{', '.join(sections_present)} -- retrieve that content with "
                f"{', '.join(_tools_for_sections(sections_present))}."
            )
        return hint

    parts = []
    if is_abbrev_like:
        parts.append(
            "Try using the full generic/brand name instead of an abbreviation."
        )
    if name_based:
        parts.append(
            "Try removing punctuation/hyphens, checking spelling, or using a longer drug name."
        )
    if section:
        # `warnings_and_precautions` used to be suggested here. It is the printed
        # heading, not an openFDA field -- it is not in openFDA's searchable-field
        # list for drug/label and `search=_exists_:warnings_and_precautions`
        # returns NOT_FOUND, so the suggestion could never work. Name the real
        # sibling sections and the tools that return them instead. Only sections
        # with a known sibling get the PLR/legacy explanation: it is a fact about
        # the warnings family, and asserting it of an unrelated section
        # (pharmacogenomics, say) points the reader at sections that are not
        # related to theirs at all.
        siblings = LABEL_SECTION_SIBLINGS.get(section)
        if siblings:
            hint = (
                f"This label section ('{section}') may be missing for that "
                f"product -- FDA labels split this content by format, with "
                f"modern PLR labels using 'warnings_and_cautions' and legacy/OTC "
                f"labels using 'warnings'/'precautions'. Try a related section: "
                f"{', '.join(siblings)}."
            )
            sibling_tools = _tools_for_sections(siblings)
            if sibling_tools:
                hint += f" Corresponding tools: {', '.join(sibling_tools)}."
        else:
            hint = (
                f"This label section ('{section}') is absent from most FDA "
                f"labels; a drug can have the underlying concern documented "
                f"elsewhere on its label. Try "
                f"FDA_get_boxed_warning_info_by_drug_name or "
                f"FDA_get_warnings_by_drug_name."
            )
        parts.append(hint)
    # Fix-R44: when the empty result came from a TEXT search rather than a name
    # lookup, the thing most likely to be wrong is neither spelling nor a
    # missing section -- it is that openFDA matches a quoted string as a
    # CONTIGUOUS PHRASE. Measured live 2026-08-12 on `boxed_warning`:
    # "QT prolongation torsades de pointes" returns 4 labels and methadone is
    # not among them, while the exact phrase "torsades de pointes" returns 104
    # and methadone's boxed warning -- which carries both concepts, worded
    # differently -- is there. A caller who assembles keywords gets a small,
    # confident-looking total and concludes the drug has no such warning.
    text_fields = [f for f in searched_fields if not f.startswith("openfda.")]
    if text_fields and not name_based:
        # Each searched field is matched against its OWN value, so the message
        # names the fields but does not attach one caller-supplied string to all
        # of them -- with warning_text="torsades de pointes" and
        # indication="Hypertension" that read as though both fields were being
        # searched for the first value.
        parts.append(
            f"Note that each text field searched here "
            f"({', '.join(text_fields)}) is matched against its value as a "
            "CONTIGUOUS PHRASE, not as a set of keywords: a value matches only "
            "labels containing those words adjacently and in that order, so "
            "every extra word can only shrink the result. Search one short "
            "exact phrase that would really appear in the text (e.g. 'torsades "
            "de pointes' rather than an assembled description), supply only the "
            "fields you need, and run several narrow searches instead of one "
            "broad one."
        )

    # The blanket "fall back to spl_product_data_elements" advice used to be
    # appended here unconditionally. That field is the raw product/ingredient
    # blob, so it matches EXCIPIENTS: searching it for "propylene glycol"
    # returns 8,346 labels whose top hits are rabeprazole, glipizide and urea --
    # a different entity's data, with openfda.brand_name and generic_name null
    # on every row so the substitution is undetectable. Recommending it in an
    # error message pointed callers straight at that failure, so the caveat now
    # travels with the advice.
    if name_based:
        parts.append(
            "As a last resort the raw text field spl_product_data_elements can "
            "be searched, but it is the product/ingredient blob: it matches "
            "products that merely CONTAIN the substance as an inactive "
            "ingredient, and those rows carry no openfda.generic_name to warn "
            "you. Check openfda.generic_name on every row before using it."
        )
    return " ".join(parts)


def _build_section_note(sibling_map, extracted_results):
    """Explain a null safety section that a sibling section actually carries.

    Returns ``None`` unless at least one returned row was annotated by
    ``extract_nested_fields`` with ``related_sections_present`` -- i.e. unless
    the requested section(s) really did come back empty while the same label
    demonstrably documents the content elsewhere. This is emitted under its own
    key (``section_note``) rather than reusing ``note``, so the existing
    fallback note is never overwritten.
    """
    if not sibling_map or not extracted_results:
        return None
    found = []
    affected = 0
    for r in extracted_results:
        present = r.get("related_sections_present")
        if not present:
            continue
        affected += 1
        for sib in present:
            if sib not in found:
                found.append(sib)
    if not found:
        return None
    requested = list(sibling_map.keys())
    tools = _tools_for_sections(found)
    return (
        f"The requested label section(s) ({', '.join(requested)}) are absent "
        f"from {affected} of the {len(extracted_results)} returned label(s). "
        f"That is a label-FORMAT difference, NOT evidence that the drug lacks "
        f"this content: modern PLR-format labels (2006-) file it under "
        f"'warnings_and_cautions' and carry no 'warnings' section, while "
        f"legacy/OTC labels do the reverse. Those label(s) DO carry: "
        f"{', '.join(found)}. That content has been added to each affected row "
        f"under its own section key, and is also retrievable via "
        f"{', '.join(tools) if tools else 'the matching FDA section tool'}. "
        f"Do not read a null section as 'this drug has no warnings'."
    )


# Round 7 + fix5_v1: smart single-ingredient, excipient-free, deduplicated, route-diverse
# label window over ALL fetched openFDA rows (up to 100) before slicing to DEFAULT_LABEL_WINDOW.
DEFAULT_LABEL_WINDOW = 8
# Labels fetched for a search by label text when the caller sets no limit.
TEXT_SEARCH_FETCH = 25
# The aggregated indication search reads every label. Their size differs a lot
# (10 KB each for "nasal congestion", 145 KB for "migraine"), so the size of
# each answer sets how many labels the next one asks for.
_AGGREGATE_FIRST_BATCH = 100
_AGGREGATE_BATCH_BYTES = 40_000_000
_OPENFDA_MAX_LIMIT = 1000
_OPENFDA_MAX_SKIP = 25000
_FIX5_OPENFDA_FILTER_VERSION = "fix5_v1"

_FIX5_SALT_AND_FORM_WORDS = frozenset(
    {
        "hydrochloride",
        "hcl",
        "sodium",
        "potassium",
        "calcium",
        "magnesium",
        "zinc",
        "sulfate",
        "phosphate",
        "bitartrate",
        "tartrate",
        "mesylate",
        "maleate",
        "succinate",
        "fumarate",
        "citrate",
        "acetate",
        "besylate",
        "monohydrate",
        "dihydrate",
        "trihydrate",
        "anhydrous",
        "napsylate",
        "propionate",
        "valerate",
        "dipropionate",
        "furoate",
        "acetonide",
        "pamoate",
        "benzoate",
        "bromide",
        "chloride",
        "nitrate",
        "oxide",
        "carbonate",
        "bicarbonate",
        "gluconate",
        "lactate",
        "stearate",
        "palmitate",
        "estolate",
        "ethylsuccinate",
        "lactobionate",
        "tosylate",
        "xinafoate",
        "olamine",
        "tromethamine",
        "meglumine",
        "disodium",
        "monosodium",
        "trisodium",
        "dipotassium",
        "extended",
        "delayed",
        "sustained",
        "controlled",
        "immediate",
        "release",
        "er",
        "xr",
        "sr",
        "cr",
        "dr",
        "oral",
        "intravenous",
        "iv",
        "injection",
        "injectable",
        "solution",
        "suspension",
        "tablet",
        "tablets",
        "capsule",
        "capsules",
        "cream",
        "ointment",
        "gel",
        "lotion",
        "patch",
        "spray",
        "drops",
        "syrup",
        "elixir",
        "powder",
        "usp",
        "nf",
        "a",
        "b",
        "c",
        "d",
        "dextrose",
        "saline",
        "water",
        "sterile",
        "for",
        "in",
        "of",
        "the",
        "with",
        "extra",
        "strength",
        "regular",
        "adult",
        "children",
        "pediatric",
        "infant",
        "concentrate",
    }
)
_FIX5_CLASS_QUERY_WORDS = frozenset(
    {
        "inhibitor",
        "inhibitors",
        "blocker",
        "blockers",
        "agonist",
        "agonists",
        "antagonist",
        "antagonists",
        "anesthesia",
        "anesthetic",
        "anesthetics",
        "block",
        "blocks",
        "therapy",
        "agent",
        "agents",
        "drug",
        "drugs",
        "anticoagulant",
        "anticoagulants",
        "antibiotic",
        "antibiotics",
        "analgesic",
        "analgesics",
        "steroid",
        "steroids",
        "diuretic",
        "diuretics",
        "opioid",
        "opioids",
        "statin",
        "statins",
        "nsaid",
        "nsaids",
        "ssri",
        "ssris",
        "snri",
        "snris",
        "acei",
        "arb",
        "arbs",
        "ppi",
        "ppis",
        "beta",
        "calcium",
        "channel",
        "regional",
        "nerve",
        "oral",
        "topical",
    }
)
_FIX5_COMBO_QUERY_RE = re.compile(r"\s+(?:and|with|plus)\s+|[/+,;]", re.I)
_FIX5_HYPHEN_COMBO_RE = re.compile(r"[a-z]{2,}-[a-z]{2,}", re.I)
_FIX5_EXCIPIENT_BOUNDARY_RE = re.compile(
    r"\b(?:cellulose|microcrystalline|croscarmellose|crospovidone|povidone|hypromellose|"
    r"starch|lactose|magnesium stearate|silicon dioxide|titanium dioxide|stearic acid|"
    r"castor oil|sodium lauryl sulfate|talc|gelatin|d&c|fd&c|ferric oxide)\b",
    re.I,
)


def _label_route(row):
    route = row.get("openfda.route")
    if isinstance(route, list) and route:
        return "/".join(str(r) for r in route)
    return "not stated"


def _label_names(row):
    parts = []
    for key in ("openfda.generic_name", "openfda.brand_name"):
        value = row.get(key)
        parts.append(
            " ".join(str(v) for v in value)
            if isinstance(value, list)
            else str(value or "")
        )
    return " ".join(parts).lower()


def _route_counts(rows):
    """Labels per route (``_label_route``), most common first."""
    counts = collections.Counter(_label_route(r) for r in rows if isinstance(r, dict))
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _fix5_norm(s):
    return re.sub(r"\s+", " ", str(s or "").lower()).strip()


def _fix5_core_tokens(s):
    toks = re.findall(r"[a-z0-9]+", _fix5_norm(s))
    return [t for t in toks if t not in _FIX5_SALT_AND_FORM_WORDS and not t.isdigit()]


def _fix5_is_combo_query(q_norm):
    return bool(
        _FIX5_COMBO_QUERY_RE.search(q_norm) or _FIX5_HYPHEN_COMBO_RE.search(q_norm)
    )


def _fix5_is_class_query(q_norm):
    toks = re.findall(r"[a-z0-9]+", q_norm)
    if not toks:
        return False
    if any(t in _FIX5_CLASS_QUERY_WORDS for t in toks):
        return True
    if (
        len(toks) == 1
        and len(toks[0]) >= 5
        and toks[0].endswith("s")
        and not toks[0].endswith(("us", "is", "ss"))
    ):
        return True
    return False


def _fix5_is_combo_ingredient_list(text, q_norm):
    t = _fix5_norm(text)
    if not t or q_norm not in t:
        return False
    parts = re.split(r"\s+(?:and|with)\s+|,\s*|\s*/\s*|\s*\+\s*|\s*;\s*|\s+-\s+", t)
    if len(parts) < 2:
        return False
    q_core = set(_fix5_core_tokens(q_norm))
    if not q_core:
        return False
    has_q, other = False, 0
    for p in parts:
        p_core = set(_fix5_core_tokens(p))
        if not p_core:
            continue
        if q_core.issubset(p_core) or p_core.issubset(q_core):
            has_q = True
        elif any(len(w) > 2 for w in p_core):
            other += 1
    return has_q and other > 0


def _fix5_product_label(row):
    for key in (
        "openfda.generic_name",
        "openfda.brand_name",
        "spl_product_data_elements",
    ):
        v = row.get(key)
        if isinstance(v, list) and v and v[0]:
            return str(v[0])[:80].strip()
        if isinstance(v, str) and v.strip():
            return v[:80].strip()
    return "(unlabeled product)"


def _fix5_classify_row(row, drug_name):
    q = _fix5_norm(drug_name)
    if not q or _fix5_is_combo_query(q):
        return "keep_combo_query"
    gens = row.get("openfda.generic_name") or []
    brs = row.get("openfda.brand_name") or []
    spls = row.get("spl_product_data_elements") or []
    if isinstance(gens, str):
        gens = [gens]
    if isinstance(brs, str):
        brs = [brs]
    if isinstance(spls, str):
        spls = [spls]
    if not gens and not brs and not spls:
        return "unknown"
    for b in brs:
        bn = _fix5_norm(b)
        if bn == q or (
            re.search(rf"\b{re.escape(q)}\b", bn)
            and not _fix5_is_combo_ingredient_list(bn, q)
        ):
            if gens and any(_fix5_is_combo_ingredient_list(g, q) for g in gens):
                return "combo"
            return "single"
    if gens:
        if any(_fix5_is_combo_ingredient_list(g, q) for g in gens):
            return "combo"
        if any(re.search(rf"\b{re.escape(q)}\b", _fix5_norm(g)) for g in gens):
            return "single"
        return "unrelated"
    if spls:
        hn = _fix5_norm((spls[0] or "")[:140])
        m = re.search(rf"\b{re.escape(q)}\b", hn)
        if not m:
            q_core = _fix5_core_tokens(q)
            if not (
                q_core and all(re.search(rf"\b{re.escape(w)}", hn) for w in q_core)
            ):
                return "unrelated"
            m = re.search(rf"\b{re.escape(q_core[0])}", hn)
        exc_m = _FIX5_EXCIPIENT_BOUNDARY_RE.search(hn)
        if (
            exc_m
            and m
            and m.start() > exc_m.start()
            and _fix5_core_tokens(hn[: exc_m.start()])
        ):
            return "unrelated"
        if m:
            seg = hn[: min(len(hn), m.end() + 45)]
            for sep_re in (
                r"([a-z0-9-]+(?:\s+[a-z0-9-]+){0,2})\s+(?:and|with)\s+([a-z0-9-]+(?:\s+[a-z0-9-]+){0,2})",
                r"([a-z0-9-]+(?:\s+[a-z0-9-]+){0,2}),\s*([a-z0-9-]+(?:\s+[a-z0-9-]+){0,2})",
                r"([a-z0-9-]+)/([a-z0-9-]+)",
            ):
                for m2 in re.finditer(sep_re, seg):
                    left, right = m2.group(1), m2.group(2)
                    if q in left or q in right:
                        other = right if q in left else left
                        if any(len(w) > 2 for w in _fix5_core_tokens(other)):
                            return "combo"
        return "single"
    return "unknown"


def _fix5_content_signature(row):
    parts = []
    for k in sorted(row):
        if k.startswith("openfda.") or k == "spl_product_data_elements":
            continue
        v = row[k]
        txt = " ".join(str(x) for x in v if x) if isinstance(v, list) else str(v or "")
        t = re.sub(r"\s+", " ", txt).strip().lower()
        if t:
            parts.append(f"{k}:{t}")
    return "\n".join(parts)


def _fix5_dedup_rows(rows):
    seen, out, dropped = set(), [], 0
    for row in rows:
        sig = _fix5_content_signature(row) if isinstance(row, dict) else ""
        if sig and sig in seen:
            dropped += 1
            continue
        if sig:
            seen.add(sig)
        out.append(row)
    return out, dropped


def _fix5_route_diverse_slice(rows, window):
    """Pick up to ``window`` rows while guaranteeing route diversity (ORAL, INTRAVENOUS, etc.)."""
    if len(rows) <= window:
        return rows
    buckets = {}
    for r in rows:
        rt = _label_route(r) if isinstance(r, dict) else "not stated"
        buckets.setdefault(rt, []).append(r)
    route_order = [rt for rt in buckets if rt != "not stated"]
    if "not stated" in buckets:
        route_order.append("not stated")
    picked = []
    while len(picked) < window:
        added = False
        for rt in route_order:
            if buckets[rt] and len(picked) < window:
                picked.append(buckets[rt].pop(0))
                added = True
        if not added:
            break
    return picked


def _default_label_window(result, arguments, window=DEFAULT_LABEL_WINDOW):
    """Filter single-ingredient / unrelated rows and exact duplicates across ALL fetched labels
    (up to 100) before slicing a route-diverse window of up to ``window`` labels.

    Never raises: falls back to ``result`` on any unexpected input shape.
    """
    try:
        if not isinstance(arguments, dict) or arguments.get("limit") is not None:
            return result
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("results"), list)
            or not result["results"]
        ):
            return result
        rows = result["results"]
        labels = [r for r in rows if isinstance(r, dict)]
        routes = _route_counts(labels)
        combination_matched = sum(
            " and " in _label_names(r) or "/" in _label_names(r) for r in labels
        )
        no_identity = sum(not _label_names(r).strip() for r in labels)

        drug_name = (
            arguments.get("drug_name")
            or arguments.get("generic_name")
            or arguments.get("medicinal_product")
        )
        q = _fix5_norm(drug_name) if isinstance(drug_name, str) else ""
        combo_excluded = 0
        unrelated_excluded = 0
        filter_note = None

        if q and not _fix5_is_combo_query(q):
            cats = [
                _fix5_classify_row(r, drug_name) if isinstance(r, dict) else "unknown"
                for r in rows
            ]
            kept_primary = [
                r
                for r, c in zip(rows, cats)
                if c in ("single", "unknown", "keep_combo_query")
            ]
            n_combo = cats.count("combo")
            n_unrel = cats.count("unrelated")
            if kept_primary:
                filtered = kept_primary
                combo_excluded = n_combo
                unrelated_excluded = n_unrel
            elif n_combo > 0:
                examples = list(
                    dict.fromkeys(
                        _fix5_product_label(r)
                        for r, c in zip(rows, cats)
                        if c == "combo"
                    )
                )[:3]
                filtered = []
                combo_excluded = n_combo
                unrelated_excluded = n_unrel
                filter_note = (
                    f"Excluded all {n_combo} multi-ingredient combination-product label(s) ({'; '.join(examples)}) "
                    f"from {len(rows)} matched records for single-ingredient query '{drug_name}' to avoid attributing "
                    f"co-ingredient risks to '{drug_name}'. Use FDA_get_drug_label_info_by_field_value or a clinical reference for "
                    f"single-ingredient '{drug_name}'."
                )
            elif n_unrel > 0 and not _fix5_is_class_query(q):
                examples = list(
                    dict.fromkeys(
                        _fix5_product_label(r)
                        for r, c in zip(rows, cats)
                        if c == "unrelated"
                    )
                )[:3]
                filtered = []
                unrelated_excluded = n_unrel
                filter_note = (
                    f"Excluded all {n_unrel} label(s) for unrelated/excipient products ({'; '.join(examples)}) "
                    f"that did not match '{drug_name}' as an active product. Use FDA_get_drug_label_info_by_field_value or a "
                    f"clinical reference for '{drug_name}'."
                )
            else:
                filtered = rows
        else:
            filtered = rows

        deduped, dedup_removed = _fix5_dedup_rows(filtered)
        shown_rows = _fix5_route_diverse_slice(deduped, window)
        # Labels the search matches at openFDA, of which only `rows` were read.
        matching = (result.get("meta") or {}).get("total")
        if not isinstance(matching, int):
            matching = len(rows)
        partial = matching > len(rows)

        # Preserve unmodified pass-through for a small result (<= window) that was
        # not filtered. Exact-name hits are returned untouched even when byte-identical
        # manufacturer rows are present: the caller asked for this specific drug and
        # result_count/meta.total must reconcile, so dedupe is reserved for the larger
        # (broadened or over-window) results where the prefix is a real risk.
        if (
            len(rows) <= window
            and not combo_excluded
            and not unrelated_excluded
            and filter_note is None
        ):
            return result

        out = dict(result)
        out["results"] = shown_rows
        out["result_count"] = len(shown_rows)
        out["duplicates_removed"] = (
            int(result.get("duplicates_removed") or 0) + dedup_removed
        )
        out["label_inventory"] = {
            "openfda_filter_version": _FIX5_OPENFDA_FILTER_VERSION,
            "labels_matched": len(rows),
            "single_ingredient_kept": len(filtered) if filter_note is None else 0,
            "combination_products_matched": combination_matched,
            "combination_products_excluded": combo_excluded,
            "unrelated_excluded": unrelated_excluded,
            "exact_duplicates_removed": dedup_removed,
            "labels_shown": len(shown_rows),
            "labels_matching_search": max(matching, len(rows)),
            "routes_of_all_matched_labels": routes,
            "routes_of_shown_labels": sorted(
                {_label_route(r) for r in shown_rows if isinstance(r, dict)}
            ),
            "labels_without_product_identity": no_identity,
        }
        if filter_note:
            out["filter_note"] = filter_note
            out["label_window_note"] = filter_note
        elif (
            len(rows) > len(shown_rows)
            or combo_excluded
            or unrelated_excluded
            or dedup_removed
        ):
            route_hint = (
                " When the product's form is known, call again with route to narrow to one route."
                if len(routes) > 1
                else ""
            )
            out["label_window_note"] = (
                f"Showing {len(shown_rows)} unique single-ingredient/matched label(s) selected across "
                f"{len(rows)} matched records "
                + (
                    f"(of {matching} matching the search; the others were not read "
                    "and are not in the counts and routes given here) "
                    if partial
                    else ""
                )
                + f"(excluded {combo_excluded} combination-product, "
                f"{unrelated_excluded} unrelated/excipient, and {dedup_removed} duplicate-manufacturer labels). "
                + (
                    "Routes among the labels read: "
                    if partial
                    else "Routes among all matched labels: "
                )
                + ", ".join(f"{k} {v}" for k, v in routes.items())
                + ". To inspect additional labels, call again with limit (up to 100) and skip."
                + route_hint
            )
        return out
    except Exception:
        return result


_POP_NOT_ESTABLISHED_RE = re.compile(
    r"(?:safety\s+and\s+effectiveness|efficacy|use)\s+in\s+(?:pediatric|neonat|preterm|geriatric)[^.]{0,120}\bnot\s+(?:been\s+)?established\b",
    re.I,
)


def _attach_population_applicability(result, return_fields):
    """Attach factual special-population section coverage strictly derived from returned FDA rows.

    Only runs for tools whose return_fields request special-population sections alongside dosing.
    """
    try:
        rf = set(return_fields or ())
        if not ({"dosage_and_administration", "pediatric_use", "geriatric_use"} <= rf):
            return result
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("results"), list)
            or not result["results"]
        ):
            return result
        rows = [r for r in result["results"] if isinstance(r, dict)]
        if not rows:
            return result

        def _row_text(row, keys):
            parts = []
            for k in keys:
                v = row.get(k)
                if isinstance(v, list):
                    parts.extend(str(x) for x in v if x)
                elif isinstance(v, str) and v.strip():
                    parts.append(v)
            return " ".join(parts)

        has_ped = sum(bool(r.get("pediatric_use")) for r in rows)
        has_ger = sum(bool(r.get("geriatric_use")) for r in rows)
        has_spec = sum(bool(r.get("use_in_specific_populations")) for r in rows)
        all_txt = " ".join(
            _row_text(
                r,
                (
                    "dosage_and_administration",
                    "pediatric_use",
                    "geriatric_use",
                    "use_in_specific_populations",
                    "contraindications",
                ),
            )
            for r in rows
        )
        all_low = all_txt.lower()
        caveat_hits = list(
            dict.fromkeys(
                m.group(0).strip() for m in _POP_NOT_ESTABLISHED_RE.finditer(all_txt)
            )
        )[:3]

        out = dict(result)
        out["population_applicability"] = {
            "labels_inspected": len(rows),
            "labels_with_pediatric_use": has_ped,
            "labels_with_geriatric_use": has_ger,
            "labels_with_specific_populations": has_spec,
            "mentions_preterm_or_neonate": any(
                w in all_low
                for w in ("preterm", "premature", "neonate", "neonatal", "newborn")
            ),
            "mentions_renal_adjustment": any(
                w in all_low
                for w in (
                    "renal impairment",
                    "creatinine clearance",
                    "crcl",
                    "gfr",
                    "hemodialysis",
                )
            ),
            "mentions_hepatic_adjustment": any(
                w in all_low
                for w in (
                    "hepatic impairment",
                    "cirrhosis",
                    "child-pugh",
                    "liver disease",
                )
            ),
            "mentions_bronchospasm_or_asthma": any(
                w in all_low for w in ("bronchospasm", "bronchospastic", "asthma")
            ),
            "not_established_statements": caveat_hits,
            "clinical_note": (
                "Verify whether the returned FDA label dosing actually applies to the patient's "
                "age/gestational age and comorbidities; if a population is not established or "
                "lacks preterm/neonatal/geriatric guidance in the FDA label, consult clinical "
                "practice guidelines (e.g., NICE, WHO, MAGICapp, StatPearls) rather than "
                "extrapolating general adult or term-infant FDA starting doses."
            ),
        }
        return out
    except Exception:
        return result


@register_tool("FDATool")
class FDATool(BaseTool):
    def __init__(self, tool_config, endpoint_url, api_key=None):
        super().__init__(tool_config)
        fields = tool_config["fields"]
        self.search_fields = fields.get("search_fields", {})
        self.return_fields = fields.get("return_fields", [])
        self.exists = fields.get("exists", None)
        if self.exists is None:
            self.exists = self.return_fields
        self.endpoint_url = endpoint_url
        self._explicit_api_key = api_key

    @property
    def api_key(self):
        return self.credential("FDA_API_KEY") or self._explicit_api_key

    @api_key.setter
    def api_key(self, value):
        # Keep direct assignment working for callers that configure a key in code.
        self._explicit_api_key = value

    def run(self, arguments, product_clause=None, other_sections=None):
        arguments = copy.deepcopy(arguments)
        # Without a limit the caller gets a window of up to 8 labels. A drug
        # name needs many rows to choose them from: combination products and
        # duplicates of one drug are filtered out. A search by label text does
        # not, and openFDA sends whole labels, ~180 KB each: 100 of them were
        # 17.9 MB for FDA_get_drug_names_by_boxed_warning("suicidal").
        if arguments.get("limit") is None:
            by_name = "drug_name" in self.search_fields
            arguments["limit"] = 100 if by_name else TEXT_SEARCH_FETCH
        mapped_arguments = map_properties_to_openfda_fields(
            arguments, self.search_fields
        )
        return search_openfda(
            mapped_arguments,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            exists=self.exists,
            return_fields=self.return_fields,
            exist_option="OR",
            product_clause=product_clause,
            other_sections=other_sections,
        )


# Dosage-form and formulation words callers often attach to a drug name
# ("verapamil SR", "cyanocobalamin nasal spray", "dalfampridine extended-release").
# openFDA matches on product names, so such a name can miss every label. Longest
# first, so "nasal spray" is removed before "spray" would strand "nasal". These
# are generic words, never drug names: no brand-to-generic mapping is added.
_NAME_FORM_WORDS = sorted(
    {
        "extended-release",
        "extended release",
        "delayed-release",
        "delayed release",
        "orally disintegrating",
        "ophthalmic solution",
        "ophthalmic suspension",
        "oral solution",
        "oral suspension",
        "nasal spray",
        "vaginal cream",
        "rectal foam",
        "topical cream",
        "eye drops",
        "ear drops",
        "for injection",
        "injection",
        "infusion",
        "tablets",
        "tablet",
        "capsules",
        "capsule",
        "cream",
        "ointment",
        "gel",
        "foam",
        "patch",
        "spray",
        "drops",
        "solution",
        "suspension",
        "lotion",
        "powder",
        "syrup",
        "elixir",
        "inhaler",
        "inhalation",
        "film",
        "nasal",
        "vaginal",
        "rectal",
        "ophthalmic",
        "topical",
        "oral",
        "transdermal",
    },
    key=len,
    reverse=True,
)
_NAME_FORM_ABBREVIATIONS = ("sr", "er", "xr", "xl", "cr", "dr", "la", "odt", "ir")


def _explain_route(result, route, arguments, run_unfiltered):
    """Say which route was applied; on a NOT_FOUND, say which routes the name has.

    A NOT_FOUND under a route is a different answer from a NOT_FOUND for the
    name: the drug may well have labels, only not for that route. The name is
    looked up once more without the route -- through ``run_unfiltered``, the
    same search and shorter-name retry, up to 100 labels -- and the routes of
    those labels are reported, so "no ophthalmic label" is never read as "no
    such drug". A count query would be cheaper but would also count the
    products that merely list the drug as an ingredient.
    """
    try:
        if not _is_not_found(result):
            if isinstance(result, dict) and isinstance(result.get("results"), list):
                result = dict(result)
                result["route_applied"] = route
            return result
        unfiltered = run_unfiltered(dict(arguments, limit=100))
        rows = (
            unfiltered.get("results") if isinstance(unfiltered, dict) else None
        ) or []
        out = dict(result) if isinstance(result, dict) else {}
        out["route_applied"] = route
        out["routes_found_without_route"] = _route_counts(rows)
        name = arguments.get("drug_name")
        out["route_note"] = f"No label of '{name}' matched route {route}. " + (
            f"Without the route, {len(rows)} label(s) matched, with routes: "
            + ", ".join(
                f"{k} {v}" for k, v in out["routes_found_without_route"].items()
            )
            + ". Call again with one of the openFDA routes named there, or without route."
            if rows
            else "Without the route nothing matched either, so the name itself found no label."
        )
        return out
    except Exception:
        return result


def _attach_other_section_tools(result):
    """Replace the rows' ``other_sections_present`` with one map: section -> its tool and label count.

    Built from the rows actually returned (after the label window), so it never
    points at a section only a label left out of the response carries.
    """
    try:
        if not isinstance(result, dict) or not isinstance(result.get("results"), list):
            return result
        rows = [dict(r) if isinstance(r, dict) else r for r in result["results"]]
        counts = collections.Counter(
            s
            for r in rows
            if isinstance(r, dict)
            for s in r.pop("other_sections_present", None) or ()
        )
        out = dict(result, results=rows)
        if counts:
            out["other_section_tools"] = {
                s: {"tool": _section_tool(s), "labels": counts[s]}
                for s in LABEL_DECISION_SECTIONS
                if s in counts
            }
            out["other_sections_note"] = (
                f"Of the {len(rows)} label(s) returned, 'labels' of them also carry "
                "each section in other_section_tools; its 'tool' returns that section "
                "(call it with the same drug_name, and the same route if one was given)."
            )
        return out
    except Exception:
        return result


def _strip_form_words(text):
    previous = None
    while text != previous:
        previous = text
        text = re.sub(
            r"\s+\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|%|units?|iu)(?:/\S+)?\s*$",
            "",
            text,
            flags=re.I,
        )
        for word in _NAME_FORM_WORDS:
            text = re.sub(r"[\s-]+" + re.escape(word) + r"$", "", text, flags=re.I)
        text = re.sub(
            r"\s+(?:" + "|".join(_NAME_FORM_ABBREVIATIONS) + r")\.?$",
            "",
            text,
            flags=re.I,
        )
        text = text.strip(" ,-")
    return text


def _drug_name_candidates(name):
    """Shorter names to retry after a NOT_FOUND, most specific first.

    "BETHKIS (tobramycin)" -> ["BETHKIS", "tobramycin"]; "verapamil SR" ->
    ["verapamil"]. A name that yields nothing shorter returns an empty list, so
    a supplement or a drug class is never turned into a guessed product.
    """
    original = re.sub(r"\s+", " ", name).strip()
    bases = [original]
    bracket = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", original)
    if bracket:
        bases = [bracket.group(1), bracket.group(2)]
    out = []
    for base in bases:
        for candidate in (_strip_form_words(base), base.strip(" ,-")):
            if (
                len(candidate) >= 3
                and candidate.lower() != original.lower()
                and candidate.lower() not in [c.lower() for c in out]
            ):
                out.append(candidate)
    return out


def _is_not_found(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except Exception:
            return False
    return (
        isinstance(result, dict)
        and isinstance(result.get("error"), dict)
        and result["error"].get("code") == "NOT_FOUND"
    )


def _retry_with_normalised_names(result, arguments, run, max_retries=3):
    """After a NOT_FOUND, retry the same call with a shorter drug name.

    Only a NOT_FOUND is retried; any other outcome, including an error, is
    returned untouched. The first retry that finds a label wins, and says
    which name was searched, because a shorter name can match other forms of
    the same drug. Never raises: it may only add a result, never lose one.
    """
    try:
        if not _is_not_found(result):
            return result
        name = arguments.get("drug_name")
        if not isinstance(name, str) or not name.strip():
            return result
        for candidate in _drug_name_candidates(name)[:max_retries]:
            retry = run(dict(arguments, drug_name=candidate))
            if not isinstance(retry, dict) or _is_not_found(retry):
                continue
            if retry.get("error") and not retry.get("results"):
                continue
            retry = dict(retry)
            retry["name_normalised_from"] = name
            retry["name_searched_as"] = candidate
            note = (
                f"No label matched the name '{name}'. Matched after shortening it "
                f"(dropping a bracketed second name or dosage-form and strength "
                f"words): searched as '{candidate}'. The results can therefore "
                f"include other forms or formulations of the same drug -- check the "
                f"route and dosage form on each record before relying on it."
            )
            retry["note"] = (retry["note"] + " " + note) if retry.get("note") else note
            return retry
        return result
    except Exception:
        return result


@register_tool("FDADrugLabel")
class FDADrugLabelTool(FDATool):
    def __init__(self, tool_config, api_key=None):
        endpoint_url = "https://api.fda.gov/drug/label.json"
        super().__init__(tool_config, endpoint_url, api_key)

    def _is_chembl_id(self, value):
        """Check if the value looks like a ChEMBL ID"""
        if not isinstance(value, str):
            return False
        # Normalize to uppercase for consistent handling
        return value.upper().startswith("CHEMBL")

    def _convert_id_to_drug_name(self, chembl_id):
        """Convert ChEMBL ID to drug name using OpenTargets API"""
        try:
            # Directly call GraphQL API (most efficient, no tool overhead)
            result = _execute_opentargets_query(chembl_id)

            if result and isinstance(result, dict):
                # Extract drug name from result
                drug = None
                if "drug" in result:
                    drug = result["drug"]
                elif "data" in result and "drug" in result["data"]:
                    drug = result["data"]["drug"]

                if drug:
                    # Prefer generic name, fallback to name, then trade names
                    name = drug.get("name")
                    if name:
                        msg = f"Converted ChEMBL ID {chembl_id} to drug name: {name}"
                        print(msg)
                        return name

                    # Try trade names as fallback
                    trade_names = drug.get("tradeNames", [])
                    if trade_names:
                        msg = (
                            f"Converted ChEMBL ID {chembl_id} "
                            f"to trade name: {trade_names[0]}"
                        )
                        print(msg)
                        return trade_names[0]

            # No drug name found - the compound may not be approved as a drug
            msg = (
                f"Warning: Could not convert ChEMBL ID {chembl_id} "
                f"to drug name. This compound may not be approved as a drug "
                f"or may not be available in the OpenTargets database."
            )
            print(msg)
            return None
        except Exception as e:
            msg = f"Error converting ChEMBL ID {chembl_id} to drug name: {e}"
            print(msg)
            return None

    def run(self, arguments):
        """Override run to support ChEMBL ID conversion"""
        arguments = copy.deepcopy(arguments)

        # Check if drug_name parameter is a ChEMBL ID
        drug_name = arguments.get("drug_name")
        # Only process if drug_name is a non-empty string
        if drug_name and isinstance(drug_name, str) and drug_name.strip():
            # Strip whitespace before checking
            drug_name = drug_name.strip()
            if self._is_chembl_id(drug_name):
                # Normalize ChEMBL ID to uppercase (OpenTargets API expects uppercase)
                chembl_id = drug_name.upper()
                # Convert ChEMBL ID to drug name
                converted_name = self._convert_id_to_drug_name(chembl_id)
                if converted_name:
                    arguments["drug_name"] = converted_name
                else:
                    # If conversion fails, provide helpful error message
                    error_msg = (
                        f"Could not convert ChEMBL ID {drug_name} to drug name. "
                        f"This compound (ChEMBL ID: {drug_name}) may not be "
                        f"approved as a drug yet, or it may not be available "
                        f"in the OpenTargets database. Please provide a drug "
                        f"name directly if you know it, or check if this "
                        f"compound is actually approved as a pharmaceutical "
                        f"drug."
                    )
                    return {"status": "error", "error": error_msg}
            else:
                # Not a ChEMBL ID, use original value (strip whitespace)
                arguments["drug_name"] = drug_name

        # The route selects among the products a name covers. On the tools that
        # search by name it is not an openFDA search field but a filter every
        # query stage keeps; FDA_get_drug_names_by_route searches on it itself.
        route = clause = None
        if "route" not in self.search_fields:
            route = arguments.pop("route", None)
            if route is not None and str(route).strip():
                route, error = normalise_route(route)
                if error:
                    return {"status": "error", "error": error}
                clause = route_clause(route)
            else:
                route = None
        other_sections = (
            LABEL_DECISION_SECTIONS if "drug_name" in self.search_fields else None
        )

        # Call parent run method. A NOT_FOUND caused only by dosage-form words or
        # a bracketed second name is retried with the shorter name (#660), and
        # the window is applied to whatever that finally returns -- so a caller
        # who gave no limit gets the first labels plus an inventory of the rest
        # whether the match came from their spelling or from the retry.
        def search(args, product_clause):
            def run_parent(a):
                return FDATool.run(
                    self,
                    a,
                    product_clause=product_clause,
                    other_sections=other_sections,
                )

            return _retry_with_normalised_names(run_parent(args), args, run_parent)

        result = search(arguments, clause)
        if route is not None:
            result = _explain_route(
                result, route, arguments, lambda args: search(args, None)
            )
        result = _attach_other_section_tools(_default_label_window(result, arguments))
        return _attach_population_applicability(result, self.return_fields)


@register_tool("FDADrugLabelSearchTool")
class FDADrugLabelSearchTool(FDATool):
    def __init__(self, tool_config=None, api_key=None):
        self.tool_config = {
            "name": "FDADrugLabelSearch",
            "description": "Retrieve information of a specific drug.",
            "label": ["search", "drug"],
            "type": "FDADrugLabelSearch",
            "parameter": {
                "type": "object",
                "properties": {
                    "drug_name": {
                        "type": "string",
                        "description": "The name of the drug.",
                        "required": True,
                    },
                    "return_fields": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "ALL",
                                "abuse",
                                "accessories",
                                "active_ingredient",
                                "adverse_reactions",
                                "alarms",
                                "animal_pharmacology_and_or_toxicology",
                                "ask_doctor",
                                "ask_doctor_or_pharmacist",
                                "assembly_or_installation_instructions",
                                "boxed_warning",
                                "calibration_instructions",
                                "carcinogenesis_and_mutagenesis_and_impairment_of_fertility",
                                "cleaning",
                                "clinical_pharmacology",
                                "clinical_studies",
                                "compatible_accessories",
                                "components",
                                "contraindications",
                                "controlled_substance",
                                "dependence",
                                "description",
                                "diagram_of_device",
                                "disposal_and_waste_handling",
                                "do_not_use",
                                "dosage_and_administration",
                                "dosage_forms_and_strengths",
                                "drug_abuse_and_dependence",
                                "drug_and_or_laboratory_test_interactions",
                                "drug_interactions",
                                "effective_time",
                                "environmental_warning",
                                "food_safety_warning",
                                "general_precautions",
                                "geriatric_use",
                                "guaranteed_analysis_of_feed",
                                "health_care_provider_letter",
                                "health_claim",
                                "how_supplied",
                                "id",
                                "inactive_ingredient",
                                "indications_and_usage",
                                "information_for_owners_or_caregivers",
                                "information_for_patients",
                                "instructions_for_use",
                                "intended_use_of_the_device",
                                "keep_out_of_reach_of_children",
                                "labor_and_delivery",
                                "laboratory_tests",
                                "mechanism_of_action",
                                "microbiology",
                                "nonclinical_toxicology",
                                "nonteratogenic_effects",
                                "nursing_mothers",
                                "openfda",
                                "other_safety_information",
                                "overdosage",
                                "package_label_principal_display_panel",
                                "patient_medication_information",
                                "pediatric_use",
                                "pharmacodynamics",
                                "pharmacogenomics",
                                "pharmacokinetics",
                                "precautions",
                                "pregnancy",
                                "pregnancy_or_breast_feeding",
                                "purpose",
                                "questions",
                                "recent_major_changes",
                                "references",
                                "residue_warning",
                                "risks",
                                "route",
                                "safe_handling_warning",
                                "set_id",
                                "spl_indexing_data_elements",
                                "spl_medguide",
                                "spl_patient_package_insert",
                                "spl_product_data_elements",
                                "spl_unclassified_section",
                                "statement_of_identity",
                                "stop_use",
                                "storage_and_handling",
                                "summary_of_safety_and_effectiveness",
                                "teratogenic_effects",
                                "troubleshooting",
                                "use_in_specific_populations",
                                "user_safety_warnings",
                                "version",
                                "warnings",
                                "warnings_and_cautions",
                                "when_using",
                                "meta",
                            ],
                            "description": "Searchable field.",
                        },
                        "description": "Fields to search within drug labels.",
                        "required": True,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "The number of records to return.",
                        "required": False,
                    },
                    "skip": {
                        "type": "integer",
                        "description": "The number of records to skip.",
                        "required": False,
                    },
                },
            },
            "fields": {
                "search_fields": {
                    "drug_name": ["openfda.brand_name", "openfda.generic_name"]
                },
            },
        }
        endpoint_url = "https://api.fda.gov/drug/label.json"
        super().__init__(self.tool_config, endpoint_url, api_key)

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)
        mapped_arguments = map_properties_to_openfda_fields(
            arguments, self.search_fields
        )
        return_fields = arguments["return_fields"]
        del arguments["return_fields"]
        return search_openfda(
            mapped_arguments,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            return_fields=return_fields,
            exists=return_fields,
            exist_option="OR",
        )


@register_tool("FDADrugLabelSearchIDTool")
class FDADrugLabelSearchIDTool(FDATool):
    def __init__(self, tool_config=None, api_key=None):
        self.tool_config = {
            "name": "FDADrugLabelSearchALLTool",
            "description": "Retrieve any related information to the query.",
            "label": ["search", "drug"],
            "type": "FDADrugLabelSearch",
            "parameter": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "key words need to be searched.",
                        "required": True,
                    },
                    "return_fields": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "ALL",
                                "abuse",
                                "accessories",
                                "active_ingredient",
                                "adverse_reactions",
                                "alarms",
                                "animal_pharmacology_and_or_toxicology",
                                "ask_doctor",
                                "ask_doctor_or_pharmacist",
                                "assembly_or_installation_instructions",
                                "boxed_warning",
                                "calibration_instructions",
                                "carcinogenesis_and_mutagenesis_and_impairment_of_fertility",
                                "cleaning",
                                "clinical_pharmacology",
                                "clinical_studies",
                                "compatible_accessories",
                                "components",
                                "contraindications",
                                "controlled_substance",
                                "dependence",
                                "description",
                                "diagram_of_device",
                                "disposal_and_waste_handling",
                                "do_not_use",
                                "dosage_and_administration",
                                "dosage_forms_and_strengths",
                                "drug_abuse_and_dependence",
                                "drug_and_or_laboratory_test_interactions",
                                "drug_interactions",
                                "effective_time",
                                "environmental_warning",
                                "food_safety_warning",
                                "general_precautions",
                                "geriatric_use",
                                "guaranteed_analysis_of_feed",
                                "health_care_provider_letter",
                                "health_claim",
                                "how_supplied",
                                "id",
                                "inactive_ingredient",
                                "indications_and_usage",
                                "information_for_owners_or_caregivers",
                                "information_for_patients",
                                "instructions_for_use",
                                "intended_use_of_the_device",
                                "keep_out_of_reach_of_children",
                                "labor_and_delivery",
                                "laboratory_tests",
                                "mechanism_of_action",
                                "microbiology",
                                "nonclinical_toxicology",
                                "nonteratogenic_effects",
                                "nursing_mothers",
                                "openfda",
                                "other_safety_information",
                                "overdosage",
                                "package_label_principal_display_panel",
                                "patient_medication_information",
                                "pediatric_use",
                                "pharmacodynamics",
                                "pharmacogenomics",
                                "pharmacokinetics",
                                "precautions",
                                "pregnancy",
                                "pregnancy_or_breast_feeding",
                                "purpose",
                                "questions",
                                "recent_major_changes",
                                "references",
                                "residue_warning",
                                "risks",
                                "route",
                                "safe_handling_warning",
                                "set_id",
                                "spl_indexing_data_elements",
                                "spl_medguide",
                                "spl_patient_package_insert",
                                "spl_product_data_elements",
                                "spl_unclassified_section",
                                "statement_of_identity",
                                "stop_use",
                                "storage_and_handling",
                                "summary_of_safety_and_effectiveness",
                                "teratogenic_effects",
                                "troubleshooting",
                                "use_in_specific_populations",
                                "user_safety_warnings",
                                "version",
                                "warnings",
                                "warnings_and_cautions",
                                "when_using",
                                "meta",
                            ],
                            "description": "Searchable field.",
                        },
                        "description": "Fields to search within drug labels.",
                        "required": True,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "The number of records to return.",
                        "required": False,
                    },
                    "skip": {
                        "type": "integer",
                        "description": "The number of records to skip.",
                        "required": False,
                    },
                },
            },
            "fields": {
                "search_fields": {"query": ["id"]},
            },
        }
        endpoint_url = "https://api.fda.gov/drug/label.json"
        super().__init__(self.tool_config, endpoint_url, api_key)

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)
        mapped_arguments = map_properties_to_openfda_fields(
            arguments, self.search_fields
        )
        return_fields = arguments["return_fields"]
        del arguments["return_fields"]
        return search_openfda(
            mapped_arguments,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            return_fields=return_fields,
            exists=return_fields,
            exist_option="OR",
        )


@register_tool("FDADrugLabelFieldValueTool")
class FDADrugLabelFieldValueTool(BaseTool):
    """
    Search the openFDA drug label dataset by specifying a single openFDA field
    (e.g., "openfda.generic_name") and a corresponding field_value.

    This tool is intentionally generic and does not modify any existing
    FDA tools.
    """

    def __init__(self, tool_config, api_key=None):
        super().__init__(tool_config)
        self.endpoint_url = "https://api.fda.gov/drug/label.json"
        self._explicit_api_key = api_key

    @property
    def api_key(self):
        return self.credential("FDA_API_KEY") or self._explicit_api_key

    @api_key.setter
    def api_key(self, value):
        # Keep direct assignment working for callers that configure a key in code.
        self._explicit_api_key = value

    def run(self, arguments):
        arguments = copy.deepcopy(arguments)

        field = arguments.pop("field", None)
        field_value = arguments.pop("field_value", None)
        if not field or not field_value:
            return {
                "status": "error",
                "error": "`field` and `field_value` are required.",
            }

        # Runtime enforcement: keep the JSON config small by not inlining
        # huge enums, but still validate inputs against a known allow-list.
        allowed_fields = {
            "abuse",
            "accessories",
            "active_ingredient",
            "adverse_reactions",
            "alarms",
            "animal_pharmacology_and_or_toxicology",
            "ask_doctor",
            "ask_doctor_or_pharmacist",
            "assembly_or_installation_instructions",
            "boxed_warning",
            "calibration_instructions",
            "carcinogenesis_and_mutagenesis_and_impairment_of_fertility",
            "cleaning",
            "clinical_pharmacology",
            "clinical_studies",
            "compatible_accessories",
            "components",
            "contraindications",
            "controlled_substance",
            "dependence",
            "description",
            "diagram_of_device",
            "disposal_and_waste_handling",
            "do_not_use",
            "dosage_and_administration",
            "dosage_forms_and_strengths",
            "drug_abuse_and_dependence",
            "drug_and_or_laboratory_test_interactions",
            "drug_interactions",
            "effective_time",
            "environmental_warning",
            "food_safety_warning",
            "general_precautions",
            "geriatric_use",
            "guaranteed_analysis_of_feed",
            "health_care_provider_letter",
            "health_claim",
            "how_supplied",
            "id",
            "inactive_ingredient",
            "indications_and_usage",
            "information_for_owners_or_caregivers",
            "information_for_patients",
            "instructions_for_use",
            "intended_use_of_the_device",
            "keep_out_of_reach_of_children",
            "labor_and_delivery",
            "laboratory_tests",
            "mechanism_of_action",
            "microbiology",
            "nonclinical_toxicology",
            "nonteratogenic_effects",
            "nursing_mothers",
            "openfda",
            "openfda.brand_name",
            "openfda.generic_name",
            "other_safety_information",
            "overdosage",
            "package_label_principal_display_panel",
            "patient_medication_information",
            "pediatric_use",
            "pharmacodynamics",
            "pharmacogenomics",
            "pharmacokinetics",
            "precautions",
            "pregnancy",
            "pregnancy_or_breast_feeding",
            "purpose",
            "questions",
            "recent_major_changes",
            "references",
            "residue_warning",
            "risks",
            "route",
            "safe_handling_warning",
            "set_id",
            "spl_indexing_data_elements",
            "spl_medguide",
            "spl_patient_package_insert",
            "spl_product_data_elements",
            "spl_unclassified_section",
            "statement_of_identity",
            "stop_use",
            "storage_and_handling",
            "summary_of_safety_and_effectiveness",
            "teratogenic_effects",
            "troubleshooting",
            "use_in_specific_populations",
            "user_safety_warnings",
            "version",
            "warnings",
            "warnings_and_cautions",
            "when_using",
        }

        if field not in allowed_fields:
            return {
                "status": "error",
                "error": (
                    f"Invalid `field`: {field}. "
                    "Use one of the documented FDA drug label fields."
                ),
            }

        return_fields = arguments.pop("return_fields", None)
        if return_fields is None:
            # Keep output small by default.
            return_fields = [
                "openfda.brand_name",
                "openfda.generic_name",
                "id",
                "set_id",
            ]
        if return_fields != "ALL":
            if not isinstance(return_fields, list) or not return_fields:
                return {
                    "status": "error",
                    "error": ('`return_fields` must be "ALL" or a non-empty list.'),
                }
            invalid = [rf for rf in return_fields if rf not in allowed_fields]
            if invalid:
                return {
                    "status": "error",
                    "error": (
                        "Invalid `return_fields` value(s): "
                        + ", ".join(invalid)
                        + ". Use only documented FDA drug label fields."
                    ),
                }

        # Build openFDA search_fields mapping expected by search_openfda()
        arguments["search_fields"] = {field: str(field_value)}

        # `return_fields` is a PROJECTION (which fields to return), NOT a match
        # filter. The user already pinned the record via field:value; do not add
        # `_exists_:{return_field}` constraints — otherwise asking for a field the
        # matched record lacks (e.g. boxed_warning for a drug with none) yields
        # NOT_FOUND and the fallback returns a DIFFERENT drug. Missing projected
        # fields should come back null for the requested record.
        return search_openfda(
            arguments,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            return_fields=return_fields,
            exists=None,
            exist_option="OR",
        )


@register_tool("FDADrugLabelGetDrugGenericNameTool")
class FDADrugLabelGetDrugGenericNameTool(FDADrugLabelTool):
    def __init__(self, tool_config=None, api_key=None):
        if tool_config is None:
            tool_config = {
                "name": "get_drug_generic_name",
                "description": "Get the drug’s generic name based on the drug's generic or brand name.",
                "parameter": {
                    "type": "object",
                    "properties": {
                        "drug_name": {
                            "type": "string",
                            "description": "The generic or brand name of the drug.",
                            "required": True,
                        }
                    },
                },
                "fields": {
                    "search_fields": {
                        "drug_name": ["openfda.brand_name", "openfda.generic_name"]
                    },
                    "return_fields": ["openfda.generic_name"],
                },
                "type": "FDADrugLabelGetDrugGenericNameTool",
                "label": ["FDADrugLabel", "purpose", "FDA"],
            }

        from .data.fda_drugs_with_brand_generic_names_for_tool import drug_list

        self.brand_to_generic = {
            drug["brand_name"]: drug["generic_name"] for drug in drug_list
        }
        self.generic_to_brand = {
            drug["generic_name"]: drug["brand_name"] for drug in drug_list
        }

        super().__init__(tool_config, api_key)

    def run(self, arguments):
        drug_info = {}

        drug_name = arguments.get("drug_name")
        if "-" in drug_name:
            drug_name = drug_name.split("-")[
                0
            ]  # to handle some drug names such as tarlatamab-dlle
        if drug_name in self.brand_to_generic:
            drug_info["openfda.generic_name"] = self.brand_to_generic[drug_name]
            drug_info["openfda.brand_name"] = drug_name
        elif drug_name in self.generic_to_brand:
            drug_info["openfda.brand_name"] = self.generic_to_brand[drug_name]
            drug_info["openfda.generic_name"] = drug_name
        else:
            results = super().run(arguments)
            if results is not None:
                drug_info["openfda.generic_name"] = results["results"][0][
                    "openfda.generic_name"
                ][0]
                drug_info["openfda.brand_name"] = results["results"][0][
                    "openfda.brand_name"
                ][0]
                print("drug_info", drug_info)
            else:
                drug_info = None
        return drug_info


@register_tool("FDADrugLabelAggregated")
class FDADrugLabelGetDrugNamesByIndicationAggregated(FDADrugLabelTool):
    """
    Enhanced version of FDA_get_drug_names_by_indication that:
    - Iterates through all results in batches (no limit)
    - Aggregates results by generic name
    - Returns one entry per generic name with indication and all brand names
    """

    def __init__(self, tool_config, api_key=None):
        super().__init__(tool_config, api_key)

    def run(self, arguments):
        """
        Run the aggregated drug names search by indication.

        Iterates through all results in batches, aggregates by
        generic name, and returns a list where each entry contains:
        - generic_name: The generic drug name
        - indication: The indication (from input)
        - brand_names: List of all brand names for this generic name
        """
        arguments = copy.deepcopy(arguments)
        indication = arguments.get("indication")

        if not indication:
            return {"status": "error", "error": "indication parameter is required"}

        # Dictionary to aggregate results by generic name
        # Key: generic_name (normalized), Value: set of brand names
        aggregated_results = {}

        # openFDA sends whole labels: a batch of 1000 was 109 MB in one response
        # for "migraine" (measured 2026-12-24).
        step = _AGGREGATE_FIRST_BATCH
        skip = 0
        total_fetched = 0
        total_available = None
        stopped = None
        max_iterations = 1000  # Safety limit to prevent infinite loops

        iteration = 0
        while iteration < max_iterations:
            iteration += 1

            # Prepare arguments for this batch
            batch_arguments = {"indication": indication, "limit": step, "skip": skip}

            # Call parent run method to get results
            batch_result = super().run(batch_arguments)

            # Check for errors
            if batch_result is None or "error" in batch_result:
                # If we've already fetched some results, return what we have
                if total_fetched > 0:
                    error = (batch_result or {}).get("error")
                    if isinstance(error, dict):
                        error = error.get("message") or error.get("code")
                    stopped = f"openFDA failed on a later page ({error})"
                    break
                # Otherwise return the error
                error_msg = "No results returned"
                return batch_result if batch_result else {"error": error_msg}

            # Extract results
            results = batch_result.get("results", [])
            meta = batch_result.get("meta", {})

            # Process each result
            for result in results:
                generic_names = result.get("openfda.generic_name", [])
                brand_names = result.get("openfda.brand_name", [])

                # Handle both list and single value cases
                if not isinstance(generic_names, list):
                    generic_names = [generic_names] if generic_names else []
                if not isinstance(brand_names, list):
                    brand_names = [brand_names] if brand_names else []

                # Normalize and process generic names
                for generic_name in generic_names:
                    if not generic_name:
                        continue

                    # Normalize generic name (uppercase, strip whitespace)
                    normalized_generic = str(generic_name).upper().strip()

                    if normalized_generic:
                        # Initialize if not exists
                        if normalized_generic not in aggregated_results:
                            aggregated_results[normalized_generic] = set()

                        # Add all brand names for this generic name
                        for brand_name in brand_names:
                            if brand_name:
                                normalized_brand = str(brand_name).strip()
                                if normalized_brand:
                                    aggregated_results[normalized_generic].add(
                                        normalized_brand
                                    )

            total_fetched += len(results)

            # A page can hold fewer rows than asked for before the end, because
            # duplicates are dropped from it, so the total decides.
            total_available = meta.get("total", None)
            if total_available is None:
                if len(results) < step:
                    break
            elif skip + step >= total_available:
                break

            # Move to next batch
            skip += step
            if skip > _OPENFDA_MAX_SKIP:
                stopped = "openFDA does not serve matches further down the list"
                break
            size = getattr(_LAST_ANSWER, "size", 0)
            if size:
                step = min(
                    max(int(_AGGREGATE_BATCH_BYTES * step / size), 100),
                    _OPENFDA_MAX_LIMIT,
                )

        # Convert aggregated results to list format
        result_list = []
        for generic_name, brand_names_set in sorted(aggregated_results.items()):
            result_list.append(
                {
                    "generic_name": generic_name,
                    "indication": indication,
                    "brand_names": sorted(list(brand_names_set)),
                }
            )

        out_meta = {
            "total_generic_names": len(result_list),
            "total_records_processed": total_fetched,
            "indication": indication,
        }
        if stopped:
            out_meta["incomplete"] = (
                f"{stopped}, so these names come from the first {total_fetched} of "
                f"{total_available} matching labels. Use a narrower indication."
            )
        return {"meta": out_meta, "results": result_list}


@register_tool("FDADrugLabelStats")
class FDADrugLabelGetDrugNamesByIndicationStats(FDADrugLabelTool):
    """
    Enhanced version using FDA count API to efficiently aggregate drug names
    by indication. Uses count mechanism to get brand_name and generic_name
    distributions without fetching full records.
    """

    def __init__(self, tool_config, api_key=None):
        super().__init__(tool_config, api_key)

    def run(self, arguments):
        """
        Run the aggregated drug names search using count API.

        Uses count API to:
        1. Get all unique generic names for the indication
        2. For each generic name, get corresponding brand names
        3. Return aggregated results
        """
        arguments = copy.deepcopy(arguments)
        indication = arguments.get("indication")

        if not indication:
            return {"status": "error", "error": "indication parameter is required"}

        # Step 1: Get all unique generic names using count API
        # Build search query for indication
        # Use the same logic as parent class for building search query
        indication_processed = indication.replace(" and ", " ")
        indication_processed = indication_processed.replace(" AND ", " ")
        indication_processed = " ".join(indication_processed.split())
        # Remove or escape quotes to avoid query errors
        indication_processed = indication_processed.replace('"', "")
        indication_processed = indication_processed.replace("'", "")
        indication_query = indication_processed.replace(" ", "+")
        search_query = f'indications_and_usage:"{indication_query}"'

        # Get all unique generic names using count API (use large limit)
        generic_count_params = {
            "search": search_query,
            "count": "openfda.generic_name.exact",
            "limit": 1000,  # Large limit to get all results
        }

        generic_count_result = search_openfda(
            generic_count_params,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            return_fields=[],
            exist_option="OR",
        )

        # Handle no matches found as empty result, not error
        if generic_count_result is None:
            all_generic_names_data = []
        elif "error" in generic_count_result:
            # Check if it's a "No matches found" error
            error_msg = str(generic_count_result.get("error", {}))
            if "No matches found" in error_msg or "NOT_FOUND" in error_msg:
                all_generic_names_data = []
            else:
                return generic_count_result
        else:
            all_generic_names_data = generic_count_result.get("results", [])

        if not all_generic_names_data:
            return {
                "meta": {
                    "total_generic_names": 0,
                    "total_brand_names": 0,
                    "indication": indication,
                    "generic_names_complete": True,
                    "brand_names_complete": True,
                    "api_count_term_limit": 1000,
                    "warning": None,
                },
                "results": {"generic_names": [], "brand_names": []},
            }

        # Step 2: Get all brand names using count API (only 2 API calls total)
        brand_count_params = {
            "search": search_query,
            "count": "openfda.brand_name.exact",
            "limit": 1000,  # Large limit to get all results
        }

        brand_count_result = search_openfda(
            brand_count_params,
            endpoint_url=self.endpoint_url,
            api_key=self.api_key,
            return_fields=[],
            exist_option="OR",
        )

        # Handle no matches found as empty result, not error
        brand_count_failed = False
        if brand_count_result is None:
            brand_names_data = []
            brand_count_failed = True
        elif "error" in brand_count_result:
            # Check if it's a "No matches found" error
            error_msg = str(brand_count_result.get("error", {}))
            if "No matches found" in error_msg or "NOT_FOUND" in error_msg:
                brand_names_data = []
            else:
                # For other errors, still return generic names if available
                brand_names_data = []
                brand_count_failed = True
        else:
            brand_names_data = brand_count_result.get("results", [])

        # Format generic names
        generic_names_list = [
            {"term": item.get("term", "").strip(), "count": item.get("count", 0)}
            for item in all_generic_names_data
            if item.get("term", "").strip()
        ]
        generic_names_list = sorted(generic_names_list, key=lambda x: x["term"])

        # Format brand names
        brand_names_list = [
            {"term": item.get("term", "").strip(), "count": item.get("count", 0)}
            for item in brand_names_data
            if item.get("term", "").strip()
        ]
        brand_names_list = sorted(brand_names_list, key=lambda x: x["term"])

        generic_names_complete = len(all_generic_names_data) < 1000
        brand_names_complete = not brand_count_failed and len(brand_names_data) < 1000
        incomplete_parts = []
        if not generic_names_complete:
            incomplete_parts.append(
                "generic-name distribution reached openFDA's 1,000-term count limit"
            )
        if brand_count_failed:
            incomplete_parts.append("brand-name count request failed")
        elif not brand_names_complete:
            incomplete_parts.append(
                "brand-name distribution reached openFDA's 1,000-term count limit"
            )

        return {
            "meta": {
                "total_generic_names": len(generic_names_list),
                "total_brand_names": len(brand_names_list),
                "indication": indication,
                "generic_names_complete": generic_names_complete,
                "brand_names_complete": brand_names_complete,
                "counts_are_lower_bounds": not (
                    generic_names_complete and brand_names_complete
                ),
                "api_count_term_limit": 1000,
                "warning": (
                    "; ".join(incomplete_parts)
                    + "; additional distinct names may exist"
                    if incomplete_parts
                    else None
                ),
            },
            "results": {
                "generic_names": generic_names_list,
                "brand_names": brand_names_list,
            },
        }


# In a Lucene query: quoted phrases and ranges, whose text can hold colons.
_LUCENE_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"|[\[{][^\]}]*[\]}]')
# The name in front of the colon that carries its value, "-" and "!" being "not".
_LUCENE_FIELD = re.compile(r"(?:^|[\s(+|])[-!]?([^\s:()\\+|!-][^\s:()\\+|]*)\s*:")
_LUCENE_PRESENCE = re.compile(r"\b_(?:exists|missing)_\s*:\s*")
# Each field checked costs a request, on searches that matched nothing only.
_MAX_FIELDS_CHECKED = 5


def _openfda_fields_searched(search):
    """The different field names a Lucene query asks about, in order."""
    query = _LUCENE_LITERAL.sub("x", search or "")
    # In "_exists_:field" the field is what follows.
    query = re.sub(_LUCENE_PRESENCE.pattern + r"([^\s()]+)", r"\1:x", query)
    return list(dict.fromkeys(_LUCENE_FIELD.findall(query)))


def _openfda_matched_nothing(result):
    """Whether this is openFDA's "No matches found!" and not a closed endpoint."""
    return (
        isinstance(result, dict)
        and result.get("status_code") == 404
        and '"NOT_FOUND"' in str(result.get("detail"))
    )


def _explain_openfda_no_match(ask, result, arguments, fields):
    """Find what a "No matches found!" means. Returns (answer, notes).

    openFDA gives this one answer to a search without matches, to a page past
    the last match and to a field name it does not know, and "Nothing to count"
    to a count over an unknown field. ``ask`` runs a request; ``fields`` are the
    field names to check. ``answer`` is None when the search has no matches.
    """
    url = result.get("url")
    notes = []
    skip, count = arguments.get("skip"), arguments.get("count")
    if skip and not count:
        first = ask({**arguments, "skip": 0, "limit": 1})
        if not _openfda_matched_nothing(first):
            if not isinstance(first, dict) or first.get("status") != "success":
                return first, notes
            total = first["data"]["meta"]["results"]["total"]
            return {
                "status": "success",
                "data": {
                    "meta": {"results": {"skip": skip, "limit": 0, "total": total}},
                    "results": [],
                },
                "url": url,
                "metadata": {
                    "returned": 0,
                    "total_results": total,
                    "has_more": False,
                    "note": (
                        f"skip={skip} is past the last of the {total} matching "
                        "records. Use a smaller skip."
                    ),
                },
            }, notes

    nothing_to_count = count and "Nothing to count" in str(result.get("detail"))
    if nothing_to_count:
        fields = [count]  # the search itself had matches
    unchecked = fields[_MAX_FIELDS_CHECKED:]
    for field in fields[:_MAX_FIELDS_CHECKED]:
        # Finds the records that carry the field, whatever its value.
        found = ask({"search": f"_exists_:{field}", "limit": 1})
        if _openfda_matched_nothing(found):
            return {
                "status": "error",
                "error": (
                    f"openFDA cannot search a field named '{field}' at this "
                    "endpoint, so a condition on it never matches and this is not "
                    "an absence of data. The name is misspelt, or belongs to "
                    "another endpoint, or openFDA returns that field without "
                    "indexing it (for example the *_table sections of labels)."
                ),
                "url": url,
                "retryable": False,
            }, notes
        if not isinstance(found, dict) or found.get("status") != "success":
            unchecked.append(field)
    if unchecked:
        notes.append(
            "Not checked whether openFDA has the field(s) "
            f"{', '.join(unchecked)}; a misspelt name gives this same answer."
        )
    if nothing_to_count:
        return {
            "status": "success",
            "data": {"meta": {}, "results": []},
            "url": url,
            "metadata": {
                "mode": "count_aggregation",
                "count_field": count,
                "returned_terms": 0,
                "has_more": False,
                "note": " ".join(
                    [f"No record of this search has a value in '{count}'.", *notes]
                ),
            },
        }, notes
    return None, notes


@register_tool("OpenFDASearchTool")
class OpenFDASearchTool(BaseRESTTool):
    """Raw openFDA search whose "No matches found!" is an answer, not a failure.

    openFDA answers a well-formed query that matches nothing with HTTP 404 and
    the code NOT_FOUND. "cisplatin is not on the shortage list" therefore came
    back as "API error (HTTP 404)", as if the lookup had not worked. A 404
    without that code (a closed endpoint) is still an error.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = super().run(arguments)
        if not _openfda_matched_nothing(result):
            return result
        answer, notes = _explain_openfda_no_match(
            super().run,
            result,
            arguments,
            _openfda_fields_searched(str(arguments.get("search") or "")),
        )
        if answer is not None:
            return answer
        # Some searches have a wider form to try, which the config names.
        hint = (self.tool_config.get("fields") or {}).get("unreachable_alternatives")
        note = (
            "openFDA has no record matching this search. Some fields match only a "
            "whole value in its exact case ('Radiology', not 'radiology')."
        )
        return {
            "status": "success",
            "data": {
                "meta": {"results": {"skip": 0, "limit": 0, "total": 0}},
                "results": [],
            },
            "url": result.get("url"),
            "metadata": {
                "returned": 0,
                "total_results": 0,
                "has_more": False,
                "note": " ".join([note, *notes, *([hint] if hint else [])]),
            },
        }


@register_tool("OpenFDADrugEventsTool")
class OpenFDADrugEventsTool(BaseRESTTool):
    """OpenFDA drug adverse event search with convenience parameters.

    Accepts a raw Lucene 'search' string, the convenience parameters
    'drug_name' and 'reaction' (which are assembled into a Lucene query), or
    ANY COMBINATION of the three: whichever are supplied are AND-ed together,
    so a raw clause narrows a named drug rather than replacing it.

    Note: MedDRA terms in FAERS use British English spelling (e.g.
    'haemorrhage' not 'hemorrhage', 'haematoma' not 'hematoma').
    """

    # Valid OpenFDA drug/event.json query parameters
    _VALID_API_PARAMS = frozenset({"search", "limit", "count", "skip", "api_key"})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        args = dict(arguments)
        drug_name = args.pop("drug_name", None)
        reaction = args.pop("reaction", None) or args.pop("adverse_event", None)

        # Strip params unknown to openFDA to avoid HTTP 400 "Invalid parameter".
        args = {k: v for k, v in args.items() if k in self._VALID_API_PARAMS}

        # Build the Lucene query from whichever of the three inputs were given.
        #
        # 'drug_name'/'reaction' used to be honoured ONLY when 'search' was
        # absent, and were silently dropped otherwise -- so
        # {"drug_name": X, "search": "serious:1", "count": <reaction facet>}
        # counted the WHOLE of FAERS and reported it as X's. Measured
        # 2026-08-12, that call returned a byte-identical payload topped by
        # DEATH 846,360 for levetiracetam, for lacosamide and for the
        # nonexistent drug "ZZZ_NOT_A_DRUG_XYZ", every one of them
        # "status": "success". The drug-name-only path answers SEIZURE 16,336
        # for levetiracetam, so the data was never the problem.
        #
        # AND-ing can only narrow the result set, never widen it, so no caller
        # can lose reports that were genuinely theirs.
        parts = []
        if drug_name:
            # Shared with the FAERS_* count/detail/analytics tools so this tool
            # cannot disagree with them about how many reports name a drug --
            # see FAERS_DRUG_NAME_FIELDS for the measurements.
            #
            # joiner=" OR " rather than the default "+OR+": this path hands the
            # finished query to requests as a `params` value, and a literal "+"
            # there is percent-encoded to %2B and reaches openFDA as a plus sign
            # instead of a separator. That is also why the AND below is " AND ".
            parts.append(faers_drug_name_clause(drug_name, joiner=" OR "))
        if reaction:
            parts.append(f'patient.reaction.reactionmeddrapt:"{reaction}"')
        raw_search = args.get("search")
        if raw_search:
            # Parenthesized only when it is about to be AND-ed with something:
            # the caller's clause may contain a top-level OR, and Lucene binds
            # AND tighter than OR -- the same trap _render_field_group
            # documents for the multi-field name group. A raw search on its own
            # is passed through byte-for-byte as the caller wrote it.
            parts.append(f"({raw_search})" if parts else raw_search)
        if not parts:
            return {
                "status": "error",
                "error": (
                    "Provide either 'search' (Lucene query) or 'drug_name'. "
                    "Example: drug_name='warfarin', reaction='haemorrhage'. "
                    "Note: MedDRA terms use British spelling (haemorrhage, haematoma, etc.)."
                ),
            }
        args["search"] = " AND ".join(parts)

        result = super().run(args)
        # OpenFDA returns 404 when no records match the query (not a server error).
        # Convert to an actionable no-results message.
        if _openfda_matched_nothing(result):
            answer, notes = _explain_openfda_no_match(
                super().run,
                result,
                args,
                # The clauses built above use fields that exist.
                _openfda_fields_searched(str(raw_search or "")),
            )
            if answer is not None:
                return answer
            query_desc = drug_name or args.get("search", "")
            reaction_hint = (
                " MedDRA terms are case-sensitive and use British spelling "
                "(e.g., 'Anaphylactic reaction' not 'anaphylaxis', "
                "'Haemorrhage' not 'hemorrhage')."
                if reaction
                else ""
            )
            return {
                "status": "success",
                "data": {"results": [], "total": 0},
                "metadata": {
                    "query": args.get("search"),
                    "note": " ".join(
                        [
                            f"No FAERS reports found for '{query_desc}'.{reaction_hint}",
                            *notes,
                        ]
                    ),
                },
            }
        return result
