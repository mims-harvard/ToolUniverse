"""Guard: MedlinePlus_search_topics_by_keyword must surface the health-topic
record's cross-references and link sets, not just title/summary/groups.

Measured live (db=healthTopics, term=diabetes, rettype=topic): the wsearch
<health-topic> record carries a MeSH descriptor (D003920 'Diabetes Mellitus'),
a list of authoritative external resources (site), related MedlinePlus topics,
other-language editions, see-references and the responsible NIH institute. The
wrapper formatted only title, meta_desc, url, language, rank, also_called,
summary and groups, so every one of those was dropped with no other tool to
recover them from.

Each row below is the explicit upstream key the wrapper now reads, with the
field the response now carries. Restore the old formatter (drop any of these
`.get(...)` reads) and the matching row goes red.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SRC = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "medlineplus_tool.py"
)
CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "medlineplus_tools.json"
)

_SOURCE = SRC.read_text(encoding="utf-8")
_CONFIG = CONFIG.read_text(encoding="utf-8")

# (upstream key the wrapper must read, output field the schema must declare, why)
SURFACED = [
    (
        'health_topic.get("mesh-heading")',
        "mesh_headings",
        "the MeSH descriptor id/term the topic is indexed under, for cross-referencing",
    ),
    (
        'health_topic.get("site")',
        "sites",
        "the authoritative external resources MedlinePlus links from the page",
    ),
    (
        'health_topic.get("related-topic")',
        "related_topics",
        "the other MedlinePlus health topics the page links to",
    ),
    (
        'health_topic.get("other-language")',
        "other_languages",
        "the editions of the topic in other languages",
    ),
    (
        'health_topic.get("see-reference")',
        "see_references",
        "the alternative search terms the topic is indexed under",
    ),
    (
        'health_topic.get("primary-institute")',
        "primary_institute",
        "the NIH institute responsible for the topic",
    ),
]


@pytest.mark.parametrize(
    "read_expr, field, why", SURFACED, ids=[f for _, f, _ in SURFACED]
)
def test_wrapper_reads_the_health_topic_field(read_expr, field, why):
    assert read_expr in _SOURCE, (
        f"medlineplus_tool.py no longer reads upstream `{read_expr}`, which is "
        f"{why}."
    )


@pytest.mark.parametrize("field", [f for _, f, _ in SURFACED])
def test_return_schema_declares_the_surfaced_field(field):
    assert f'"{field}"' in _CONFIG, (
        f"MedlinePlus_search_topics_by_keyword returns `{field}` and its "
        "return_schema does not declare it"
    )
