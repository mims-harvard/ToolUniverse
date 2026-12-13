"""Thera-SAbDab search/target/summary operations dropped the curated record.

The ``?all=true`` page embeds the full per-therapeutic record (isotype, VH/VL
sequences heavy1/light1/heavy2/light2, PDB structural coverage struc100/99/
95to98, companies, approved/active/discontinued conditions, development
technology, notes) in each detail href. ``_get_therapeutic_sequences`` parsed
those hrefs, but ``search_therapeutics``, ``search_by_target`` and
``get_all_therapeutics`` went through ``_parse_search_results``, the visible
six-column table, and silently dropped ~15 fields the same single fetch already
carried -- for a sequence/structure database that is the substance.

Separately, the href parser unescaped only ``&amp;`` and left HTML numeric
entities in place. An apostrophe in a format like "Bispecific (VH-VK-VH'-VL
Homodimer)" is ``&#39;``; parse_qs split the query at its ``&`` and dropped
every field after it (target, status, VH/VL sequences). Measured live on
2026-12-12: 18 records lost data this way -- e.g. acimtamig came back with
target/status/sequences all null.

The fix reads the rich records everywhere (``_load_all_therapeutics`` delegates
to ``_load_all_sequences``) and unescapes the whole href with
``html.unescape``. This guard is RED on origin/main and GREEN after.
"""

from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"


def _source(module):
    path = SRC / module
    assert path.is_file(), f"{module} is not in src/tooluniverse"
    return path.read_text()


def test_href_is_unescaped_with_html_unescape_not_just_ampersand():
    source = _source("therasabdab_tool.py")
    assert "html_lib.unescape(href)" in source, "href numeric entities not unescaped"
    assert 'href.replace("&amp;", "&")' not in source, (
        "the &amp;-only replace drops fields after a &#39; entity"
    )


def test_search_operations_read_the_rich_record_parser():
    source = _source("therasabdab_tool.py")
    # The three list/summary operations load through _load_all_therapeutics,
    # which must now delegate to the rich href parser so the curated fields
    # (sequences, structures, companies, conditions) are surfaced.
    assert "return self._load_all_sequences()" in source
    # And the rich parser builds the full field set.
    for key in ("heavy1", "light1", "struc100", "companies", "conditions_approved"):
        assert f'"{key}"' in source, f"rich record dropped {key}"
