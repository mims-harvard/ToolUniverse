"""Skills, examples, docs and compose scripts read only the fields the Open Targets tools give.

Open Targets replaced ``knownDrugs`` with ``drugAndClinicalCandidates`` and
dropped ``isApproved``. The tools followed; skill scripts went on reading the old
names with ``.get()`` and reported no drugs. scripts/check_open_targets_fields.py
compares what is read with what each tool's query asks for.
"""

import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_open_targets_fields", REPO / "scripts" / "check_open_targets_fields.py"
)
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)

BY_DISEASE = "OpenTargets_get_associated_drugs_by_disease_efoId"
BY_TARGET = "OpenTargets_get_associated_drugs_by_target_ensemblID"
# What the tool class adds beside the fields of the query.
ADDED = {"returned", "truncated", "page"}


@pytest.fixture(scope="module")
def trees():
    return checker.load_trees()


def test_everything_shipped_reads_fields_that_exist(capsys):
    assert checker.main([]) == 0, capsys.readouterr().out


def _beyond(declared, asked, path=()):
    for key, below in declared.items():
        if key not in asked:
            if key not in ADDED:
                yield ".".join((*path, key))
        elif asked[key]:
            yield from _beyond(below, asked[key], (*path, key))


def test_return_schemas_declare_only_fields_the_query_asks_for():
    promised = {}
    for name in ("opentarget_tools.json", "opentarget_genetics_tools.json"):
        for tool in json.loads((checker.DATA_DIR / name).read_text(encoding="utf-8")):
            asked = checker.query_tree(tool)
            declared = checker.schema_tree(tool)
            extra = [
                field
                for field in _beyond(declared, asked)
                if field not in ("error", "error_details", "metadata")
            ]
            if extra:
                promised[tool["name"]] = extra
    assert promised == {}


@pytest.mark.parametrize(
    "source, fields",
    [
        (
            # chained .get() with defaults, then a loop
            f"r = tu.tools.{BY_TARGET}(ensemblId='E')\n"
            "drugs = r.get('data', {}).get('target', {})\n"
            "for row in drugs.get('knownDrugs', {}).get('rows', []):\n"
            "    pass\n",
            ["data.target.knownDrugs"],
        ),
        (
            # the tool named in a string; a comprehension; `or {}`
            f"r = execute_tool('{BY_DISEASE}', {{'efoId': 'M'}})\n"
            "d = (r['data'] or {}).get('disease') or {}\n"
            "rows = d['drugAndClinicalCandidates']['rows']\n"
            "ok = [x for x in rows if x.get('drug', {}).get('isApproved')]\n"
            "old = [x for x in rows if x.get('phase') == 4]\n",
            [
                "data.disease.drugAndClinicalCandidates.rows.drug.isApproved",
                "data.disease.drugAndClinicalCandidates.rows.phase",
            ],
        ),
        (
            # a name bound again belongs to the new value
            f"r = tu.tools.{BY_DISEASE}(efoId='M')\n"
            "r = other_tool()\n"
            "r['data']['knownDrugs']\n",
            [],
        ),
        (
            # today's fields, and a value given to a helper
            f"r = tu.tools.{BY_DISEASE}(efoId='M')\n"
            "rows = r['data']['disease']['drugAndClinicalCandidates']['rows']\n"
            "stages = [x['maxClinicalStage'] for x in rows]\n"
            "summary = helper(r)\n"
            "summary['knownDrugs']\n",
            [],
        ),
    ],
)
def test_python_reads_are_traced_to_the_tool(trees, source, fields):
    assert [field for _, _, field in checker.check_python(source, trees)] == fields


@pytest.mark.parametrize(
    "text, fields",
    [
        (
            f"| `{BY_DISEASE}` | `{{data: {{disease: {{knownDrugs: {{count}}}}}}}}` |",
            ["data.disease.knownDrugs"],
        ),
        (
            f"### {BY_TARGET}\n\n**Response**: `data.target.knownDrugs.rows[]`",
            ["data.target.knownDrugs"],
        ),
        (
            f"```python\nr = tu.tools.{BY_TARGET}(ensemblId='E')\n"
            "n = r['data']['target']['knownDrugs']['count']\n```",
            ["data.target.knownDrugs"],
        ),
        (
            f".. code-block:: python\n\n   r = call('{BY_TARGET}', {{}})\n"
            "   n = r['data']['target']['knownDrugs']\n",
            ["data.target.knownDrugs"],
        ),
        # a mention in prose, and the shape of another tool in the next row
        (f"`{BY_TARGET}` no longer has a knownDrugs or isApproved field.", []),
        (f"| `{BY_TARGET}` | drugs |\n| `Other_tool` | `data.genes.nodes` |", []),
    ],
)
def test_markdown_shapes_belong_to_the_tool_named(trees, text, fields):
    assert [field for _, _, field in checker.check_markdown(text, trees)] == fields
