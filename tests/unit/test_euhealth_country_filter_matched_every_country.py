"""The EU Health country/language filters matched the wrong datasets.

`spatial` is an EU Vocabularies IRI whose tail is the ISO 3166-1 alpha-3 code
(".../authority/country/deu"). The filter used to be a substring test against
the whole IRI, so:

* ``country="IT"`` matched every dataset -- "it" is a substring of
  "authority" -- and the unfiltered set came back as Italy's;
* ``country="Germany"`` and ``language="English"`` matched nothing, although
  the tools' own parameter text offers exactly those forms.

Measured live on the shared euhealth datastore (338 datasets, 2026-12-29):
euhealthinfo_search_cancer with country="IT" returned all 22 cancer datasets
across 13 countries, 2 of them Italian; with country="Germany", 0.
"""

from tooluniverse.euhealth.tools_runtime import _match_country, _match_language

COUNTRY_IRI = "https://publications.europa.eu/resource/authority/country/{}"
LANGUAGE_IRI = "https://publications.europa.eu/resource/authority/language/{}"

# The codes the shared datastore actually carries.
CORPUS_COUNTRIES = (
    "nor",
    "bel",
    "esp",
    "gbr",
    "aut",
    "svn",
    "deu",
    "hrv",
    "fin",
    "nld",
    "est",
    "ita",
    "mlt",
    "cze",
    "swe",
    "pol",
    "srb",
    "hun",
    "rou",
    "ltu",
    "prt",
    "fra",
)


def _matching(want):
    """The corpus countries a `country=<want>` filter keeps."""
    return [c for c in CORPUS_COUNTRIES if _match_country(COUNTRY_IRI.format(c), want)]


def test_alpha2_country_code_does_not_match_every_country():
    """'IT' is a substring of 'authority': it used to match all 22 countries."""
    assert _matching("IT") == ["ita"]
    assert _matching("it") == ["ita"]


def test_country_name_resolves_to_its_alpha3_code():
    """The documented 'Germany' form used to match nothing at all."""
    assert _matching("Germany") == ["deu"]
    assert _matching("germany") == ["deu"]
    assert _matching("Norway") == ["nor"]
    assert _matching("United Kingdom") == ["gbr"]


def test_alpha3_country_code_still_matches_exactly():
    assert _matching("DEU") == ["deu"]
    assert _matching("srb") == ["srb"]


def test_unrecognisable_country_is_not_a_filter():
    """An unreadable filter must not be applied as 'everything'."""
    assert _matching("Atlantis") == []


def test_country_iri_for_another_country_never_matches_on_the_title():
    """The title rescue must not override an explicit, different country."""
    assert not _match_country(
        COUNTRY_IRI.format("nor"), "Germany", title="german national cohort"
    )


def test_language_name_and_iso_codes_resolve_to_the_stored_code():
    for want in ("English", "english", "en", "eng"):
        assert _match_language([LANGUAGE_IRI.format("eng")], want), want
        assert not _match_language([LANGUAGE_IRI.format("slv")], want), want


def test_language_variants_of_one_language_all_match():
    """Norwegian is stored as 'nno' in the datastore, not 'nor'."""
    assert _match_language([LANGUAGE_IRI.format("nno")], "Norwegian")
    assert _match_language([LANGUAGE_IRI.format("rom")], "ro")


def test_unrecognisable_language_is_not_a_filter():
    assert not _match_language([LANGUAGE_IRI.format("eng")], "Klingon")
