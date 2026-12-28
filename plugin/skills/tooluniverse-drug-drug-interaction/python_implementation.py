#!/usr/bin/env python3
"""Write a report on what the sources say about a drug pair.

The report quotes: label sections and DrugBank entries, each sentence with its
source (see ddi_sources.py). It gives no verdict, no severity and no score.
Numbers of articles and of FAERS reports are shown as numbers only.

    python ddi_pipeline.py sildenafil nitroglycerin
"""

import os
import sys
from datetime import datetime

from tooluniverse import ToolUniverse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ddi_sources  # noqa: E402

PHARMACOLOGY = "drugbank_get_pharmacology_by_drug_name_or_drugbank_id"
TOOLS = [
    "RxNorm_get_drug_names",
    "RxClass_get_drug_classes",
    "RxClass_get_class_members",
    ddi_sources.DRUGBANK,
    *(tool for tool, _ in ddi_sources.SECTIONS.values()),
    PHARMACOLOGY,
    "PubMed_search_articles",
    "OpenFDA_search_drug_events",
]


class DDIAnalyzer:
    """Asks the sources about a drug pair and writes the report."""

    def __init__(self, tu=None):
        if tu is None:
            tu = ToolUniverse()
            tu.load_tools(include_tools=TOOLS)
        self.tu = tu

    def _call(self, name, arguments):
        return self.tu.run({"name": name, "arguments": arguments})

    def _ask(self, label, failed, name, arguments):
        """The answer, or None after recording that this source failed."""
        try:
            answer = self._call(name, arguments)
            kind, message = ddi_sources._error(answer)
        except Exception as error:
            answer, kind, message = None, "failed", f"{type(error).__name__}: {error}"
        if kind == "failed":
            failed.append({"source": label, "status": "failed", "detail": message})
            return None
        return answer if kind is None else {}

    def analyze(self, drug_a, drug_b, output_file=None):
        """Ask about one pair. Returns the finding and writes the report file."""
        output_file = output_file or f"DDI_report_{drug_a}_{drug_b}.md".replace(
            " ", "_"
        )
        # The file exists from the start, so an interrupted run is visible.
        with open(output_file, "w") as file:
            file.write(f"# {drug_a} + {drug_b}\n\n[Analyzing...]\n")

        finding = ddi_sources.collect(self._call, drug_a, drug_b)
        failed = finding["failed"]
        finding["pharmacology"] = self._pharmacology(finding, failed)
        finding["counts"] = self._counts(finding, failed)
        finding["timestamp"] = datetime.now().isoformat(timespec="seconds")

        # The line on failed sources comes first, before the title.
        text = ddi_sources.to_markdown(finding)
        with open(output_file, "w") as file:
            file.write(text + self._appendix(finding))
        finding["report_file"] = output_file
        return finding

    def _pharmacology(self, finding, failed):
        """How each drug works, as DrugBank describes it."""
        found = {}
        for info in finding["drugs"].values():
            for record in info["records"]:
                answer = self._ask(
                    f"DrugBank pharmacology, {record}",
                    failed,
                    PHARMACOLOGY,
                    {"query": record, "exact_match": True, "limit": 1},
                )
                results = ((answer or {}).get("data") or {}).get("results") or []
                text = results[0].get("mechanism_of_action") if results else None
                if text:
                    found[record] = text
        return found

    def _counts(self, finding, failed):
        """How often the two appear together. None means: not known."""
        first, second = (info["ingredients"][0] for info in finding["drugs"].values())
        articles = self._ask(
            "PubMed",
            failed,
            "PubMed_search_articles",
            {
                "query": f'"{first}"[Title/Abstract] AND "{second}"[Title/Abstract]'
                ' AND "interaction"[Title/Abstract]',
                "max_results": 10,
            },
        )
        reports = self._ask(
            "FAERS",
            failed,
            "OpenFDA_search_drug_events",
            {
                "search": f'patient.drug.medicinalproduct:"{first}"'
                f' AND patient.drug.medicinalproduct:"{second}"',
                "limit": 1,
            },
        )
        rows = (articles or {}).get("data") or []
        meta = (((reports or {}).get("data") or {}).get("meta") or {}).get("results")
        return {
            "articles": None if articles is None else rows,
            "faers_reports": None if reports is None else (meta or {}).get("total", 0),
        }

    def _appendix(self, finding):
        lines = ["", "### How each drug works (DrugBank)", ""]
        for name, text in finding["pharmacology"].items():
            lines += [f"**{name}**: {text}", ""]
        if not finding["pharmacology"]:
            lines += ["No description found.", ""]
        counts = finding["counts"]
        lines += [
            "### Counts",
            "",
            "Numbers of articles and reports say how often the two drugs are"
            " written about or taken together. They say nothing on severity.",
            "",
        ]
        articles, reports = counts["articles"], counts["faers_reports"]
        if articles is None:
            lines.append("- PubMed: not known, the source failed")
        else:
            at_least = "at least " if len(articles) >= 10 else ""
            lines.append(f"- PubMed: {at_least}{len(articles)} articles")
            lines += [f"  - {a.get('title')} (PMID {a.get('pmid')})" for a in articles]
        lines.append(
            "- FAERS: not known, the source failed"
            if reports is None
            else f"- FAERS: {reports} reports list both drugs"
        )
        lines += ["", f"Written {finding['timestamp']}.", ""]
        return "\n".join(lines)


def main():
    pairs = (
        [tuple(sys.argv[1:3])]
        if len(sys.argv) > 2
        else [
            ("warfarin", "amoxicillin"),
            ("simvastatin", "ketoconazole"),
        ]
    )
    analyzer = DDIAnalyzer()
    for drug_a, drug_b in pairs:
        finding = analyzer.analyze(drug_a, drug_b)
        print(
            f"{drug_a} + {drug_b}: {len(finding['named'])} sentences name the other"
            f" drug, {len(finding['class'])} name a class, {len(finding['open'])}"
            f" open questions, {len(finding['failed'])} sources failed."
            f" Read {finding['report_file']}"
        )


if __name__ == "__main__":
    main()
