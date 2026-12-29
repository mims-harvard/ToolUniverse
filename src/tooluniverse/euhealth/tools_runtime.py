"""
EU Health Information Portal runtime utilities: topic search and deep-dive.

What this module does
---------------------
- Exposes ~20 topic search helpers defined by `TOPICS` (e.g., cancer, vaccination, mental health).
- Shapes results from the local `euhealth` collection into a stable schema for agents.
- Provides `euhealthinfo_deepdive(...)` to classify outgoing links from dataset landing pages.

Dependencies
------------
- Assumes the `euhealth` collection (SQLite + FAISS) already exists at:
  <user_cache_dir>/embeddings/euhealth.db and euhealth.faiss.
  You can either:
  (a) download the shared/official build, or
  (b) build your own with any embedding model/provider.

Search method behavior (very important)
---------------------------------------
- Public tools accept `method="keyword"|"embedding"|"hybrid"` (default "hybrid").
- If the local `euhealth` library is the **shared/official build** (embedded with
  `text-embedding-3-small`) then:
    * embedding/hybrid are **allowed** only when the caller resolves to **Azure + text-embedding-3-small**,
    * otherwise we **force `"keyword"`** (no error; tools still return results).
- If the local `euhealth` library was **built by the user** with any other model/provider,
  the requested method is **honored** (no forcing).

Practical outcomes
------------------
- No `.env` or a non-matching env (not Azure + text-embedding-3-small): tools fall back to keyword automatically.
- Matching env (Azure + text-embedding-3-small): embedding and hybrid work as requested.
- Custom local build (any model/provider): embedding/hybrid/keyword all work as requested.

Result schema (summary)
-----------------------
{
  "uuid": str,
  "title": str,
  "landing_page": str,
  "license": str | null,
  "keywords": List[str],
  "themes": List[str],         # stored as URIs, case-insensitive matching
  "language": List[str] | null,
  "spatial": str | null,
  "snippet": str               # first ~N chars of text
}

Case-insensitive themes
-----------------------
The EU FDP encodes themes as lower-cased URIs while topic specs use upper-case ontology prefixes
(e.g., "NCIT_", "DOID_"). Filtering is implemented case-insensitively to avoid false negatives.

Public API
----------
- TOPICS: Dict[str, dict]
    Each entry defines: seed terms, optional theme prefixes, and default limits.
- euhealthinfo_search_<topic>(..., method="hybrid", top_k=25, language=None, country=None, term_override=None)
    Runs search against the `euhealth` collection and returns shaped dataset summaries.
- euhealthinfo_deepdive(uuids=None, topic=None, links_per=3, method="hybrid", limit=10)
    For each dataset UUID (or top-N from a topic), inspects landing pages and classifies outgoing links:
    {"url", "classification": "direct_file" | "html_portal" | "login_or_error" | "error" | "unknown",
     "http_status"?, "content_type"?, "notes"?}

Notes
-----
- De-duplication by dataset UUID is applied when merging keyword/embedding hits.
- Network access is required only for `deepdive` (to fetch landing pages).
- If someone bypasses these tools and hits `SearchEngine` directly, the fallback rule won’t apply.

See also
--------
- euhealth_live.py         : builder script that creates `euhealth` docs and vectors
- tooluniverse/data/euhealth_tools.json : tool registration
"""

from __future__ import annotations
from typing import List, Dict, Any, Optional
from tooluniverse.database_setup.search import SearchEngine
from tooluniverse.database_setup.provider_resolver import (
    resolve_provider,
    resolve_model,
)
from tooluniverse.euhealth.euhealth_live import deep_dive_for_datasets
from tooluniverse.database_setup.sqlite_store import SQLiteStore, normalize_text
from tooluniverse.utils import get_user_cache_dir
import os

# -----------------
# Topic definitions
# -----------------
TOPICS: Dict[str, Dict[str, Any]] = {
    "euhealthinfo_search_cancer": {
        "terms": ["cancer", "oncology", "tumor", "tumour", "neoplasm"],
        "themes": ["NCIT_", "DOID_"],
    },
    "euhealthinfo_search_cancer_registry": {
        "terms": ["cancerregistry", "incidence", "prevalence", "mortality", "survival"],
        "themes": ["NCIT_", "DOID_"],
    },
    "euhealthinfo_search_deaths": {
        "terms": ["deaths", "mortality", "allcausemortality", "deathstatistics"],
        "themes": [],
    },
    "euhealthinfo_search_causes_of_death": {
        "terms": ["causeofdeath", "causesofdeath", "icd", "mortalitycauses"],
        "themes": ["IDO_", "DOID_"],
    },
    "euhealthinfo_search_births": {
        "terms": ["births", "natality", "birthrate", "perinatal"],
        "themes": [],
    },
    "euhealthinfo_search_infectious_diseases": {
        "terms": [
            "infectiousdisease",
            "communicabledisease",
            "epidemic",
            "surveillance",
        ],
        "themes": ["IDO_", "OBI_", "MONDO_"],
    },
    "euhealthinfo_search_covid_19": {
        "terms": [
            "covid19",
            "coronavirus",
            "sarscov2",
            "pandemic",
            "seroprevalence",
            "wastewater",
        ],
        "themes": ["COVIDO_", "MONDO_", "DOID_"],
    },
    "euhealthinfo_search_healthcare_expenditure": {
        "terms": ["healthexpenditure", "healthspending", "healthcosts", "financing"],
        "themes": [],
    },
    "euhealthinfo_search_diabetes_mellitus_epidemiology_registry": {
        "terms": [
            "diabetes",
            "type1",
            "type2",
            "gestational",
            "registry",
            "epidemiology",
        ],
        "themes": ["EFO_", "DOID_"],
    },
    "euhealthinfo_search_hospital_in_patient_data": {
        "terms": [
            "hospitalinpatient",
            "hospitalisation",
            "admissions",
            "beds",
            "staylength",
        ],
        "themes": ["OMIT_", "EFO_"],
    },
    "euhealthinfo_search_population_health_survey": {
        "terms": [
            "populationhealthsurvey",
            "healthinterviewsurvey",
            "his",
            "hes",
            "ehis",
        ],
        "themes": ["OMIT_", "EFO_"],
    },
    "euhealthinfo_search_key_indicators_registries_surveys": {
        "terms": ["keyindicators", "registries", "surveys", "publichealthprofiles"],
        "themes": [],
    },
    "euhealthinfo_search_surveillance_mortality_rates": {
        "terms": ["surveillance", "mortalityrates", "deathmonitoring"],
        "themes": ["IDO_", "DOID_"],
    },
    "euhealthinfo_search_surveillance": {
        "terms": ["surveillance", "monitoring", "sentinel", "longitudinal"],
        "themes": ["IDO_", "OBI_"],
    },
    "euhealthinfo_search_primary_care_workforce": {
        "terms": [
            "primarycare",
            "generalpractice",
            "gp",
            "paediatrics",
            "gynaecology",
            "workforce",
            "staffing",
        ],
        "themes": [],
    },
    "euhealthinfo_search_obesity": {
        "terms": [
            "obesity",
            "bmi",
            "overweight",
            "lifestyle",
            "riskfactors",
            "nutrition",
            "physicalactivity",
        ],
        "themes": ["OMIT_", "EFO_"],
    },
    "euhealthinfo_search_vaccination": {
        "terms": [
            "vaccination",
            "immunisation",
            "immunization",
            "vaccinecoverage",
            "adversereactions",
        ],
        "themes": ["VO_", "EFO_"],
    },
    "euhealthinfo_search_mental_health": {
        "terms": [
            "mentalhealth",
            "depression",
            "anxiety",
            "wellbeing",
            "psychological",
            "psychiatric",
        ],
        "themes": ["OMIT_", "EFO_"],
    },
    "euhealthinfo_search_disability": {
        "terms": [
            "disability",
            "impairment",
            "functionallimitation",
            "accessibility",
            "qualityofcare",
        ],
        "themes": ["OMIT_", "EFO_"],
    },
    "euhealthinfo_search_alcohol_tobacco_psychoactive_use": {
        "terms": [
            "alcohol",
            "tobacco",
            "smoking",
            "vaping",
            "psychoactive",
            "addiction",
            "drugabuse",
            "substanceuse",
        ],
        "themes": ["SCDO_", "GSSO_"],
    },
}

# -----------------
# Search utilities
# -----------------
_se: Optional[SearchEngine] = None


def _se_singleton() -> SearchEngine:
    global _se
    if _se is None:
        default_db = os.path.join(get_user_cache_dir(), "embeddings", "euhealth.db")
        _se = SearchEngine(db_path=default_db)
    return _se


def _shape_from_datastore(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    shaped = []
    for r in rows:
        meta = r.get("metadata") or {}
        shaped.append(
            {
                "uuid": meta.get("uuid") or r.get("doc_key"),
                "title": meta.get("title") or (r.get("text") or "")[:120],
                "landing_page": meta.get("landing_page", ""),
                "license": meta.get("license", ""),
                "keywords": meta.get("keywords", []),
                "themes": meta.get("themes", []),
                "language": meta.get("language", []),
                "spatial": meta.get("spatial", ""),
                "snippet": (r.get("text") or "")[:280],
            }
        )
    return shaped


# The EU FDP writes `spatial` as an EU Vocabularies IRI whose tail is the
# ISO 3166-1 alpha-3 code, lower-cased (".../authority/country/deu"), and
# `language` as the same kind of IRI with an ISO 639-2 code (".../language/
# deu"). Both filters used to be plain substring tests against the whole IRI,
# which is wrong in both directions, measured live on the shared datastore
# (338 datasets, 2026-12-29):
#   country="IT"      -> all 22 cancer datasets, 13 countries, 2 of them
#                        Italian: "it" is a substring of "authority", so the
#                        filter matched every record and returned the
#                        unfiltered set as if it were Italy's.
#   country="Germany" -> 0, though the tool's own parameter text offers
#                        "full names (e.g. 'Germany')"; "DEU" returns 4.
#   language="English"-> 0, though the parameter text offers "full names
#                        (e.g. 'English')"; "en" returns the English ones.
# So a caller's value is resolved to the code set the IRI can actually carry
# and matched against the IRI tail only.
_COUNTRIES = (
    # alpha-2, alpha-3, English name
    ("AL", "alb", "Albania"),
    ("AM", "arm", "Armenia"),
    ("AT", "aut", "Austria"),
    ("BA", "bih", "Bosnia and Herzegovina"),
    ("BE", "bel", "Belgium"),
    ("BG", "bgr", "Bulgaria"),
    ("CH", "che", "Switzerland"),
    ("CY", "cyp", "Cyprus"),
    ("CZ", "cze", "Czechia"),
    ("DE", "deu", "Germany"),
    ("DK", "dnk", "Denmark"),
    ("EE", "est", "Estonia"),
    ("EL", "grc", "Greece"),
    ("ES", "esp", "Spain"),
    ("FI", "fin", "Finland"),
    ("FR", "fra", "France"),
    ("GB", "gbr", "United Kingdom"),
    ("GE", "geo", "Georgia"),
    ("HR", "hrv", "Croatia"),
    ("HU", "hun", "Hungary"),
    ("IE", "irl", "Ireland"),
    ("IS", "isl", "Iceland"),
    ("IT", "ita", "Italy"),
    ("LI", "lie", "Liechtenstein"),
    ("LT", "ltu", "Lithuania"),
    ("LU", "lux", "Luxembourg"),
    ("LV", "lva", "Latvia"),
    ("MD", "mda", "Moldova"),
    ("ME", "mne", "Montenegro"),
    ("MK", "mkd", "North Macedonia"),
    ("MT", "mlt", "Malta"),
    ("NL", "nld", "Netherlands"),
    ("NO", "nor", "Norway"),
    ("PL", "pol", "Poland"),
    ("PT", "prt", "Portugal"),
    ("RO", "rou", "Romania"),
    ("RS", "srb", "Serbia"),
    ("RU", "rus", "Russia"),
    ("SE", "swe", "Sweden"),
    ("SI", "svn", "Slovenia"),
    ("SK", "svk", "Slovakia"),
    ("TR", "tur", "Türkiye"),
    ("UA", "ukr", "Ukraine"),
)

_COUNTRY_BY_ALIAS: Dict[str, str] = {}
for _a2, _a3, _name in _COUNTRIES:
    for _alias in (_a2, _a3, _name):
        _COUNTRY_BY_ALIAS[_alias.lower()] = _a3
_COUNTRY_BY_ALIAS.update(
    {
        "czech republic": "cze",
        "the netherlands": "nld",
        "holland": "nld",
        "uk": "gbr",
        "great britain": "gbr",
        "england": "gbr",
        "scotland": "gbr",
        "wales": "gbr",
        "greece": "grc",
        "turkey": "tur",
        "macedonia": "mkd",
        "slovak republic": "svk",
    }
)
_COUNTRY_NAME_BY_CODE = {a3: name for _a2, a3, name in _COUNTRIES}
del _a2, _a3, _name, _alias

# The datastore carries ISO 639-2 codes, and for several languages the EU list
# uses the bibliographic variant or a dialect code (Romanian as "rom",
# Norwegian as "nno"), so one request maps to a set of acceptable tails.
_LANGUAGES = (
    ("bs", ("bos",), "Bosnian"),
    ("cs", ("ces", "cze"), "Czech"),
    ("da", ("dan",), "Danish"),
    ("de", ("deu", "ger"), "German"),
    ("el", ("ell", "gre"), "Greek"),
    ("en", ("eng",), "English"),
    ("es", ("spa",), "Spanish"),
    ("et", ("est",), "Estonian"),
    ("fi", ("fin",), "Finnish"),
    ("fr", ("fra", "fre"), "French"),
    ("hr", ("hrv",), "Croatian"),
    ("hu", ("hun",), "Hungarian"),
    ("hy", ("hye", "arm"), "Armenian"),
    ("is", ("isl", "ice"), "Icelandic"),
    ("it", ("ita",), "Italian"),
    ("lt", ("lit",), "Lithuanian"),
    ("lv", ("lav",), "Latvian"),
    ("mt", ("mlt",), "Maltese"),
    ("nl", ("nld", "dut"), "Dutch"),
    ("no", ("nor", "nno", "nob"), "Norwegian"),
    ("pl", ("pol",), "Polish"),
    ("pt", ("por",), "Portuguese"),
    ("ro", ("ron", "rum", "rom"), "Romanian"),
    ("ru", ("rus",), "Russian"),
    ("sk", ("slk", "slo"), "Slovak"),
    ("sl", ("slv",), "Slovenian"),
    ("sr", ("srp", "scc"), "Serbian"),
    ("sv", ("swe",), "Swedish"),
    ("tr", ("tur",), "Turkish"),
    ("uk", ("ukr",), "Ukrainian"),
)

_LANGUAGE_BY_ALIAS: Dict[str, frozenset] = {}
for _a2, _codes, _name in _LANGUAGES:
    _codeset = frozenset(_codes)
    for _alias in (_a2, _name, *_codes):
        _LANGUAGE_BY_ALIAS[_alias.lower()] = _codeset
del _a2, _codes, _name, _codeset, _alias


def _iri_tail(value: str) -> str:
    return (value or "").strip().lower().rstrip("/").rsplit("/", 1)[-1]


def resolve_country(want: str) -> Optional[str]:
    """The ISO 3166-1 alpha-3 code a country filter means, or None.

    None means "this is not a country I can recognise"; the caller turns that
    into an error rather than into an empty or unfiltered result set.
    """
    w = (want or "").strip().lower()
    if not w:
        return None
    code = _COUNTRY_BY_ALIAS.get(w)
    if code:
        return code
    if len(w) == 3 and w.isalpha():
        # An alpha-3 code outside the table: match it on its own terms, so a
        # datastore that grows new countries still filters correctly.
        return w
    return None


def resolve_language(want: str) -> Optional[frozenset]:
    """The set of ISO 639-2 codes a language filter means, or None."""
    w = (want or "").strip().lower()
    if not w:
        return None
    codes = _LANGUAGE_BY_ALIAS.get(w)
    if codes:
        return codes
    if len(w) == 3 and w.isalpha():
        return frozenset({w})
    return None


def country_filter_help() -> str:
    """What a country filter accepts, for an error a caller can act on."""
    return (
        "country accepts an ISO 3166-1 alpha-2 code ('DE'), an alpha-3 code "
        "('DEU') or the English country name ('Germany')"
    )


def language_filter_help() -> str:
    return (
        "language accepts an ISO 639-1 code ('en'), an ISO 639-2 code ('eng') "
        "or the English language name ('English')"
    )


def _match_country(
    spatial: str, want: str, title: str = "", keywords: Optional[List[str]] = None
) -> bool:
    """True when this dataset's `spatial` IRI is the requested country.

    `want` is any form a caller may pass -- "DE", "DEU", "Germany" -- and is
    resolved to the alpha-3 code the IRI carries. Datasets whose spatial IRI
    is not a country IRI at all (the datastore has 13 pointing at
    ".../dataset/inconnu") keep the earlier title/keyword rescue, now against
    the country's name rather than against any substring of the request.
    """
    if not (want or "").strip():
        return True
    w = resolve_country(want)
    if not w:
        # Unreadable filters are rejected up front in _topic_search_detail;
        # reaching here means no dataset can be said to match.
        return False
    tail = _iri_tail(spatial)
    if tail == w:
        return True
    if "/country/" in (spatial or "").lower():
        # A country IRI that names a different country is simply not a match.
        return False
    name = (_COUNTRY_NAME_BY_CODE.get(w) or "").lower()
    if not name:
        return False
    if name in (title or "").lower():
        return True
    return any(name in (kw or "").lower() for kw in (keywords or []))


def _match_language(langs: Optional[List[str]], want) -> bool:
    """True when any of the dataset's language IRIs is in the wanted code set.

    `want` is either a resolved code set or any form a caller may pass --
    "en", "eng", "English".
    """
    if not want:
        return True
    if isinstance(want, (set, frozenset)):
        codes = frozenset(want)
    else:
        codes = resolve_language(str(want)) or frozenset()
    if not codes:
        return False
    return any(_iri_tail(lang) in codes for lang in (langs or []))


def _topic_search(
    topic: str,
    limit: int = 25,
    top_k: int = 25,
    method: str = "hybrid",
    alpha: float = 0.5,
    country: str = "",
    language: str = "",
    term_override: str = "",
) -> List[Dict[str, Any]]:
    """
    Topic search helper.

    Parameters (common)
    -------------------
    limit : int = 25
        Max number of summaries to return.
    top_k : int = 25
        how many hits per seed term to pull from SearchEngine before dedupe.
    method : str = "hybrid"
        "keyword" | "embedding" | "hybrid". May be coerced to "keyword" for the shared build
        when the caller is not Azure + "text-embedding-3-small".
    language : Optional[str]
        Filter by language ("en", "eng", "English"), resolved to the ISO 639-2
        codes the datastore carries. An unrecognised value raises ValueError
        rather than filtering nothing.
    country : Optional[str]
        Filter by country ("DE", "DEU", "Germany"), resolved to the ISO 3166-1
        alpha-3 tail of the dataset's `spatial` IRI. An unrecognised value
        raises ValueError.
    term_override : Optional[str]
        Override to the seed terms defined in TOPICS["cancer"]["terms"].

    Returns
    -------
    List[dict] in the standard summary schema (see module docstring).

    Matching
    --------
    - Keyword: FTS5 over text.
    - Embedding: FAISS IP on L2-normalized vectors.
    - Hybrid: convex blend of keyword + embedding (alpha in [0,1]).
    - Themes: case-insensitive `startswith` against stored theme URIs.
    - Method may be auto-forced to "keyword" per the shared-build rule (see module docstring).
    """
    return _topic_search_detail(
        topic,
        limit=limit,
        top_k=top_k,
        method=method,
        alpha=alpha,
        country=country,
        language=language,
        term_override=term_override,
    )["results"]


#: Candidate rows pulled per seed term once a country/language filter is on.
#: The shared euhealth datastore holds 338 datasets, so this covers it whole
#: and the escalation below stops as soon as the pool stops growing.
_FILTERED_POOL_CEILING = 1000


def _retrieve_shaped(
    topic: str,
    terms: List[str],
    method: str,
    alpha: float,
    top_k: int,
) -> List[Dict[str, Any]]:
    """One retrieval pass: search each seed term, theme-filter, dedupe, shape."""
    spec = TOPICS[topic]
    se = _se_singleton()

    results = []
    for t in terms:
        results.extend(
            se.search_collection("euhealth", t, method=method, top_k=top_k, alpha=alpha)
        )

    if spec.get("themes"):
        filtered = []
        for r in results:
            meta = r.get("metadata") or {}
            if isinstance(meta, str):
                import json

                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            themes = meta.get("themes") or []
            # keep docs without themes, or with matching substrings
            if not themes or any(
                th.lower() in str(x).lower() for x in themes for th in spec["themes"]
            ):
                filtered.append(r)
        results = filtered

    # Deduplicate
    seen, out = set(), []
    for r in results:
        uid = r["metadata"].get("uuid") or r.get("doc_key")
        if uid not in seen:
            seen.add(uid)
            out.append(r)

    return _shape_from_datastore(out)


def _topic_search_detail(
    topic: str,
    limit: int = 25,
    top_k: int = 25,
    method: str = "hybrid",
    alpha: float = 0.5,
    country: str = "",
    language: str = "",
    term_override: str = "",
) -> Dict[str, Any]:
    """`_topic_search` plus the counts a caller needs to read the page.

    Returns {"results", "matched", "truncated", "country", "language"}.
    `matched` is how many datasets matched the topic and the filters, which is
    not the same as how many are returned: `limit` cuts the list, and a bare
    list gave a caller no way to tell a complete answer from a cut one.

    Raises ValueError when a country/language filter cannot be resolved.
    """
    # Enforce shared-build fallback rule
    method = _maybe_force_keyword(method)

    country_code = None
    if (country or "").strip():
        country_code = resolve_country(country)
        if country_code is None:
            raise ValueError(
                f"Unknown country filter {country!r}: {country_filter_help()}."
            )

    language_codes = None
    if (language or "").strip():
        language_codes = resolve_language(language)
        if language_codes is None:
            raise ValueError(
                f"Unknown language filter {language!r}: {language_filter_help()}."
            )

    spec = TOPICS[topic]

    # Use override if provided, otherwise the topic seeds
    terms = (
        [normalize_text(term_override)]
        if term_override
        else [normalize_text(t) for t in spec["terms"]]
    )

    def _apply_filters(shaped: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if country_code:
            shaped = [
                s
                for s in shaped
                if _match_country(
                    s.get("spatial", ""),
                    country_code,
                    s.get("title", ""),
                    s.get("keywords", []),
                )
            ]
        if language_codes:
            shaped = [
                s
                for s in shaped
                if _match_language(s.get("language", []), language_codes)
            ]
        return shaped

    pool_k = max(int(top_k or 25), 1)
    shaped = _retrieve_shaped(topic, terms, method, alpha, pool_k)
    matched = _apply_filters(shaped)

    # A filter applied to a `top_k`-sized page selects from the page, not from
    # the collection: cancer + country=DEU found 4 of the German datasets that
    # happened to rank in the first 25 per seed term. Widen the candidate pool
    # until it stops growing whenever a filter is on and the page is short.
    if (country_code or language_codes) and len(matched) < limit:
        previous = len(shaped)
        while pool_k < _FILTERED_POOL_CEILING:
            pool_k = min(pool_k * 4, _FILTERED_POOL_CEILING)
            shaped = _retrieve_shaped(topic, terms, method, alpha, pool_k)
            matched = _apply_filters(shaped)
            if len(shaped) == previous or len(matched) >= limit:
                break
            previous = len(shaped)

    return {
        "results": matched[:limit],
        "matched": len(matched),
        "truncated": len(matched) > limit,
        "pool_top_k": pool_k,
        "country": country_code,
        "language": sorted(language_codes) if language_codes else None,
    }


# We consider the "shared/official" euhealth build to be the one embedded with text-embedding-3-small.
# (Provider is assumed Azure for that build; we only allow emb/hybrid if caller is Azure+that model.)
_SHARED_MODEL_NAME = "text-embedding-3-small"


def _euhealth_db_path() -> str:
    return os.path.join(get_user_cache_dir(), "embeddings", "euhealth.db")


def _read_euhealth_embedding_model() -> str | None:
    """Read collections.embedding_model for 'euhealth' (None if missing)."""
    dbp = _euhealth_db_path()
    if not os.path.exists(dbp):
        return None
    try:
        st = SQLiteStore(dbp)
        cur = st.conn.execute(
            "SELECT embedding_model FROM collections WHERE name=? LIMIT 1",
            ("euhealth",),
        )
        row = cur.fetchone()
        return (row[0] or None) if row else None
    except Exception:
        return None


def _caller_is_azure_small() -> bool:
    prov = (resolve_provider(None) or "").strip().lower()
    mdl = (resolve_model(prov, None) or "").strip().lower()
    return prov == "azure" and mdl == _SHARED_MODEL_NAME


def _env_supports_fts5() -> bool:
    import sqlite3

    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        return True
    except Exception:
        return False


def _missing_datastore():
    """No database to search, which is not the same as no hit."""
    return {
        "status": "error",
        "error": (
            "EUHealth datastore not found locally (euhealth.db missing).\n"
            "Please download or build the euhealth collection.\n"
            "To install the official datastore:\n"
            "  export HF_TOKEN=YOUR_HF_TOKEN\n"
            '  tu-datastore sync-hf download --repo "agenticx/tooluniverse-datastores" --collection euhealth --overwrite\n'
        ),
        "results": [],
    }


def _maybe_force_keyword(method: str) -> str:
    """
    Enforce the shared-build compatibility rule.

    Rule:
    - If local `euhealth` is the shared/official build (embedding_model == "text-embedding-3-small"):
        * allow 'embedding' or 'hybrid' ONLY when the resolved caller is Azure + "text-embedding-3-small"
        * otherwise force 'keyword' (silent fallback)
    - If local `euhealth` is a custom build (any other model/provider, or missing model tag):
        * honor the requested method (no forcing)
    - Enforce runtime FTS5 availability (Codex-safe)
    - If euhealth.db is missing, all topic tools return a warning with empty results.

    This guarantees downloaded builds always work out of the box, while still letting
    advanced users build with any provider/model and keep full embedding/hybrid functionality.
    """
    if not os.path.exists(_euhealth_db_path()):
        return "missing_db"

    # 1. If runtime cannot do FTS5 → embedding/hybrid MUST fall back
    if method in ("embedding", "hybrid") and not _env_supports_fts5():
        return "keyword"

    if method == "keyword":
        return method

    model = (_read_euhealth_embedding_model() or "").strip().lower()
    is_shared = model == _SHARED_MODEL_NAME

    if not is_shared:
        # Custom local build — all good, use requested method
        return method

    # Shared build — only allow if caller is Azure + text-embedding-3-small
    return method if _caller_is_azure_small() else "keyword"


# -----------------
# Public API
# -----------------
def euhealthinfo_deepdive(
    uuids: Optional[List[str]] = None,
    topic: Optional[str] = None,
    limit: int = 10,
    links_per: int = 3,
    method: str = "hybrid",
    alpha: float = 0.5,
    top_k: int = 25,
    country: str = "",
    language: str = "",
    term_override: str = "",
) -> List[Dict[str, Any]]:
    """
    Classify outgoing links for a set of EU Health datasets.

    Args
    ----
    uuids:
        Explicit dataset UUIDs to inspect. If None, you must provide `topic`.
    topic:
        Name of a topic function (e.g., "euhealthinfo_search_cancer").
        When provided, the top `limit` seeds from that topic are resolved to UUIDs first.
    links_per:
        Max number of outgoing links to classify per dataset.
    method:
        Search method used when resolving from `topic` ("keyword" | "embedding" | "hybrid").
        May be coerced to "keyword" for the shared/official build unless the caller is
        Azure + "text-embedding-3-small".
    limit:
        Number of seeds to retrieve when `topic` is used.

    Returns
    -------
    dict
        {
          "datasets": [
            {
              "uuid": "...",
              "title": "...",
              "candidates": [
                {"url": "...", "classification": "direct_file", "http_status": 200, "content_type": "text/csv"},
                ...
              ]
            }, ...
          ]
        }

    Classification notes
    --------------------
    - "html_portal": Navigational portals or API consoles.
    - "login_or_error": 401/403/404 or obvious login walls.
    - "error"/"unknown": network failures or ambiguous responses.

    Raises
    ------
    ValueError if both `uuids` and `topic` are None.
    """

    if uuids:
        rows = _se_singleton().fetch_docs("euhealth", doc_keys=uuids, limit=len(uuids))
        shaped = _shape_from_datastore(rows)
        # keep caller order
        shaped.sort(
            key=lambda x: uuids.index(x["uuid"]) if x["uuid"] in uuids else 10**9
        )
        return deep_dive_for_datasets(
            [
                {
                    "uuid": s["uuid"],
                    "title": s["title"],
                    "landing_page": s["landing_page"],
                }
                for s in shaped
            ],
            max_links_per_dataset=links_per,
        )

    if topic and topic in TOPICS:
        method = _maybe_force_keyword(method)  # enforce before resolving seed
        if method == "missing_db":
            return _missing_datastore()
        seeds = _topic_search(
            topic,
            limit=limit,
            method=method,
            alpha=alpha,
            country=country,
            language=language,
            term_override=term_override,
            top_k=top_k,
        )
        return deep_dive_for_datasets(
            [
                {
                    "uuid": s["uuid"],
                    "title": s["title"],
                    "landing_page": s["landing_page"],
                }
                for s in seeds
            ],
            max_links_per_dataset=links_per,
        )

    return [{"error": "Provide euhealth UUIDs or a valid topic name."}]


# -----------------
# Dynamic export
# -----------------
__all__ = list(TOPICS.keys()) + ["euhealthinfo_deepdive"]
globals_ns = globals()
for _fname in TOPICS.keys():

    def _maker(name: str):
        def _fn(
            limit: int = 25,
            method: str = "hybrid",
            alpha: float = 0.5,
            top_k: int = 25,
            country: str = "",
            language: str = "",
            term_override: str = "",
        ):
            # --- enforce fallback BEFORE SearchEngine is ever touched ---
            actual_method = _maybe_force_keyword(method)
            if actual_method == "missing_db":
                return _missing_datastore()

            try:
                detail = _topic_search_detail(
                    name,
                    limit=limit,
                    method=actual_method,
                    alpha=alpha,
                    top_k=top_k,
                    country=country,
                    language=language,
                    term_override=term_override,
                )
            except ValueError as exc:
                # An unresolvable country/language is an error, not an empty
                # result set: "no datasets" and "I could not read your filter"
                # are different answers.
                return {"status": "error", "error": str(exc), "results": []}

            warnings = []
            if actual_method != method:
                warnings.append(
                    f"Requested '{method}' is not available without Azure + "
                    f"text-embedding-3-small. Falling back to '{actual_method}'."
                )
            if detail["truncated"]:
                warnings.append(
                    f"{detail['matched']} datasets matched among the "
                    f"{detail['pool_top_k']} candidates retrieved per seed term; "
                    f"returning the first {limit}. Raise 'limit' for the rest, "
                    "or 'top_k' to search deeper."
                )

            if not warnings:
                return detail["results"]
            return {
                "warning": " ".join(warnings),
                "matched": detail["matched"],
                "returned": len(detail["results"]),
                "pool_top_k": detail["pool_top_k"],
                "results": detail["results"],
            }

        _fn.__name__ = name
        _fn.__doc__ = f"Topic search over EUHealth shared datastore: {name}"
        return _fn

    globals_ns[_fname] = _maker(_fname)
