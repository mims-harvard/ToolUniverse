"""Regression test for FDA pharmacogenomic biomarkers drug-label links.

On the FDA Table of Pharmacogenomic Biomarkers in Drug Labeling, every Drug
cell is a hyperlink to that drug's Drugs@FDA record (the actual labeling
document the table is about), with the FDA application number in the URL
(varApplNo=...). The parser called ``get_text()`` on each cell and discarded
the href, so the pointer to the labeling record was dropped on every row under
``status: success``. This test locks in that the link and the parsed
application number are surfaced.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

# Two-row table shaped like the live FDA page: Drug cell is an anchor whose
# href carries varApplNo; the other three columns are plain text.
_HTML = """
<html><body>
<table>
  <tr>
    <th>Drug</th><th>Therapeutic Area*</th>
    <th>Biomarker&#8224;</th><th>Labeling Sections</th>
  </tr>
  <tr>
    <td><a href="http://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&varApplNo=020977">Abacavir</a></td>
    <td>Infectious Diseases</td>
    <td>HLA-B</td>
    <td>Boxed Warning, Contraindications</td>
  </tr>
  <tr>
    <td><a href="http://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&varApplNo=208716">Abemaciclib (1)</a></td>
    <td>Oncology</td>
    <td>ESR(Hormone Receptor)</td>
    <td>Indications and Usage</td>
  </tr>
</table>
</body></html>
"""


def _resp(text):
    r = MagicMock()
    r.status_code = 200
    r.text = text
    r.raise_for_status.return_value = None
    return r


class TestDrugLabelLink(unittest.TestCase):
    def _run(self, arguments):
        from tooluniverse.fda_pharmacogenomic_biomarkers_tool import (
            FDAPharmacogenomicBiomarkersTool,
        )

        tool = FDAPharmacogenomicBiomarkersTool(
            {"name": "t", "type": "FDAPharmacogenomicBiomarkersTool"}
        )
        with patch(
            "tooluniverse.fda_pharmacogenomic_biomarkers_tool.requests.get",
            return_value=_resp(_HTML),
        ):
            return tool.run(arguments)

    def test_drug_cell_link_and_application_number_surfaced(self):
        out = self._run({"drug_name": "Abacavir"})
        self.assertEqual(out["status"], "success")
        row = out["results"][0]
        self.assertEqual(row["Drug"], "Abacavir")
        self.assertEqual(
            row["DrugLabelingURL"],
            "http://www.accessdata.fda.gov/scripts/cder/daf/index.cfm"
            "?event=overview.process&varApplNo=020977",
        )
        self.assertEqual(row["ApplicationNumber"], "020977")
        # The core columns are still present and correct.
        self.assertEqual(row["Biomarker"], "HLA-B")

    def test_every_row_keeps_its_own_link(self):
        out = self._run({})
        by_drug = {r["Drug"]: r for r in out["results"]}
        self.assertEqual(by_drug["Abemaciclib (1)"]["ApplicationNumber"], "208716")
        self.assertEqual(by_drug["Abacavir"]["ApplicationNumber"], "020977")


if __name__ == "__main__":
    unittest.main()
