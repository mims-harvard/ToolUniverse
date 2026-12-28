"""The drug-interaction skill quotes its sources and judges nothing.

The answers in tests/fixtures/ddi_recorded_answers.json were recorded from
RxNorm, RxClass, DrugBank and openFDA; rows and long texts were cut, words were
not changed. The first version of this skill turned a matched word into a
verdict. It called lovastatin + gemfibrozil contraindicated on a sentence about
simvastatin, and phenelzine + pseudoephedrine on one about dextromethorphan.
"""

import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL = REPO_ROOT / "skills" / "tooluniverse-drug-drug-interaction"
ANSWERS = json.loads(
    (REPO_ROOT / "tests/fixtures/ddi_recorded_answers.json").read_text("utf-8")
)
CONTRAINDICATIONS = "FDA_get_contraindications_by_drug_name"
NOT_FOUND = {
    "status": "error",
    "error": {"code": "NOT_FOUND", "message": "No matches found!"},
}


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SKILL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ddi = _load("ddi_sources")


def recorded(name, arguments):
    return ANSWERS[json.dumps([name, arguments], sort_keys=True)]


def label(**fields):
    """An openFDA answer with one label."""
    row = {
        f"openfda.{key}" if key.endswith("_name") else key: [value]
        for key, value in fields.items()
    }
    return {"meta": {"total": 1}, "results": [row]}


def drug(*names, classes=()):
    return {
        "names": list(names),
        "classes": {ddi.normalise(c): c for c in classes},
        "recognised": True,
    }


def read(answer, field, own, partner):
    return ddi.read_section(
        answer, field, own["names"][0], own, partner["names"][0], partner
    )


def text(items):
    return " ".join(item["sentence"] for item in items)


# --- the pairs that were wrong -----------------------------------------------


def test_a_sentence_on_simvastatin_is_not_shown_as_one_on_lovastatin():
    finding = ddi.collect(recorded, "lovastatin", "gemfibrozil")

    gemfibrozil = recorded(CONTRAINDICATIONS, {"drug_name": "gemfibrozil", "limit": 25})
    assert "with simvastatin" in str(gemfibrozil), "the sentence is in the label"
    for group in ("named", "class", "open"):
        for item in finding[group]:
            if "label for gemfibrozil" in item["source"] and (
                "Contraindications" in item["source"]
            ):
                pytest.fail(f"{group}: {item['sentence']}")

    # What the lovastatin label does say, in its own words.
    assert "combined use of lovastatin with gemfibrozil should be avoided" in text(
        finding["named"]
    )


def test_a_sentence_on_dextromethorphan_is_not_shown_for_pseudoephedrine():
    finding = ddi.collect(recorded, "phenelzine", "pseudoephedrine")

    named = text(finding["named"])
    assert "dextromethorphan" not in named.lower()
    assert all(
        "pseudoephedrine" in item["sentence"].lower()
        or "phenelzine" in item["sentence"].lower()
        for item in finding["named"]
    )
    classes = text(finding["class"])
    assert "should not take sympathomimetic drugs" in classes
    assert "Do not use dextromethorphan" not in classes


def test_another_ingredient_of_a_combination_product_is_left_out():
    answer = label(
        brand_name="Cold Syrup",
        generic_name="PSEUDOEPHEDRINE HYDROCHLORIDE AND DEXTROMETHORPHAN HYDROBROMIDE",
        contraindications="Do not use dextromethorphan in patients receiving"
        " monoamine oxidase inhibitors (MAOI).",
    )
    result = read(
        answer,
        "contraindications",
        drug("pseudoephedrine"),
        drug("phenelzine", classes=["Monoamine Oxidase Inhibitors"]),
    )
    assert result["statements"] == []
    assert "dextromethorphan" in result["left_out"][0]["sentence"]


# --- the two groups ----------------------------------------------------------


def test_a_class_sentence_is_shown_as_a_question_and_the_class_has_a_source():
    finding = ddi.collect(recorded, "sildenafil", "nitroglycerin")

    item = next(
        i
        for i in finding["class"]
        if "label for sildenafil" in i["source"] and "nitrates" in i["sentence"]
    )
    assert item["heading"] == "Names a class; check whether it applies to nitroglycerin"
    assert "RxClass" in item["class"]

    item = next(i for i in finding["named"] if "Contraindications" in i["source"])
    assert item["heading"] == (
        "Named in the Contraindications section of the nitroglycerin label"
    )
    assert "sildenafil" in item["sentence"]


def test_contraindications_come_before_drugbank():
    finding = ddi.collect(recorded, "citalopram", "pimozide")
    sources = [item["source"] for item in finding["named"]]
    assert "Contraindications" in sources[0]
    assert "DrugBank" in sources[-1]


def test_a_denial_is_shown_as_it_is():
    finding = ddi.collect(recorded, "citalopram", "pimozide")
    named = text(finding["named"])
    assert "did not alter the mean AUC" in named
    assert "contraindicated" in named


def test_every_matching_sentence_is_kept():
    answer = label(
        brand_name="Drug X",
        generic_name="DRUGX",
        drug_interactions="Aspirin raises the level of Drug X. Take it with food."
        " Low-dose aspirin is not contraindicated.",
    )
    result = read(answer, "drug_interactions", drug("drugx"), drug("aspirin"))
    assert len(result["statements"]) == 2


def test_a_class_nobody_assigns_to_the_drug_is_an_open_question():
    """RxClass lists no enzyme role for posaconazole."""
    finding = ddi.collect(recorded, "triazolam", "posaconazole")
    item = next(i for i in finding["open"] if "strong cytochrome P450" in i["sentence"])
    assert "Contraindications" in item["source"]
    assert "does not say whether posaconazole belongs to it" in item["heading"]


def test_a_drugs_own_label_may_answer_the_open_question():
    answer = label(
        brand_name="Noxafil",
        generic_name="POSACONAZOLE",
        drug_interactions="Posaconazole is a strong CYP3A4 inhibitor. Voriconazole is"
        " an inhibitor of CYP3A4. Avoid use with substrates.",
    )
    said = ddi.read_own_role(
        answer, "drug_interactions", "posaconazole", drug("posaconazole")
    )
    assert [i["sentence"] for i in said] == [
        "Posaconazole is a strong CYP3A4 inhibitor."
    ]


def test_a_class_is_found_under_the_abbreviation_a_label_uses():
    answer = label(
        brand_name="Tekturna",
        generic_name="ALISKIREN",
        contraindications="Do not use Tekturna with ARBs or ACEIs in patients with"
        " diabetes.",
    )
    rows = [{"className": "Angiotensin 2 Receptor Blocker", "rela": "has_EPC"}]
    losartan = {**drug("losartan"), "classes": ddi.class_terms(rows)}
    result = read(answer, "contraindications", drug("aliskiren", "Tekturna"), losartan)
    assert [item["group"] for item in result["statements"]] == ["class"]


def test_serotonergic_drugs_are_an_open_question_in_every_section():
    """RxClass has no such class, so no drug is listed as a member."""
    answer = label(
        brand_name="Linezolid",
        generic_name="LINEZOLID",
        drug_interactions="There is a potential for interaction with adrenergic and"
        " serotonergic agents.",
    )
    fluoxetine = drug("fluoxetine", classes=["Selective Serotonin Reuptake Inhibitor"])
    result = read(answer, "drug_interactions", drug("linezolid"), fluoxetine)
    assert [item["group"] for item in result["statements"]] == ["open"]


def test_what_a_label_says_on_its_own_class_is_counted_and_not_shown():
    answer = label(
        brand_name="Ketorolac",
        generic_name="KETOROLAC",
        warnings="NSAIDs can cause fixed drug eruption. Avoid the use of ketorolac"
        " together with other NSAIDs.",
    )
    ours, theirs = drug("ketorolac"), drug("aspirin")
    ours["classes"] = theirs["classes"] = {"nsaid": "NSAID (RxClass)"}
    result = read(answer, "warnings", ours, theirs)
    assert text(result["statements"]).startswith("Avoid the use of ketorolac")
    assert result["shared_class"] == ["NSAIDs can cause fixed drug eruption."]


def test_a_class_sentence_of_a_combination_must_name_the_drug():
    """It is codeine, not aspirin, that adds to a muscle relaxant."""
    answer = label(
        brand_name="Ascomp",
        generic_name="BUTALBITAL, ASPIRIN, CAFFEINE, AND CODEINE PHOSPHATE",
        drug_interactions="Use of opioids with muscle relaxants may cause"
        " respiratory depression.",
    )
    partner = drug("nitroglycerin", classes=["Muscle relaxants"])
    result = read(answer, "drug_interactions", drug("aspirin"), partner)
    assert result["statements"] == []
    assert len(result["left_out"]) == 1


# --- words that look like a match --------------------------------------------


def test_the_salt_of_a_drug_is_not_its_partner():
    finding = ddi.collect(recorded, "losartan", "potassium chloride")
    for item in finding["named"] + finding["class"]:
        assert "potassium" in item["sentence"].lower().replace("losartan potassium", "")


def test_the_label_of_a_product_with_both_drugs_is_no_source():
    finding = ddi.collect(recorded, "ezetimibe", "simvastatin")
    assert any("SIMVASTATIN" in p.upper() for p in finding["products_with_both"])
    assert not any(
        "EZETIMIBE AND SIMVASTATIN" in item["source"].upper()
        for group in ("named", "class", "open")
        for item in finding[group]
    )
    assert "Its label is no source" in ddi.to_markdown(finding)


@pytest.mark.parametrize(
    "entry", ["Gabapentin enacarbil", "Nitroaspirin", "Levoketoconazole"]
)
def test_drugbank_matches_whole_names(entry):
    answer = {
        "data": {
            "results": [
                {
                    "drug_name": "Morphine",
                    "interacting_drugs": [
                        {"id": "DB1", "name": entry, "description": f"{entry} ..."}
                    ],
                }
            ]
        }
    }
    partner = ["gabapentin", "aspirin", "ketoconazole"]
    assert ddi.read_drugbank(answer, "morphine", partner) == []


def test_what_a_drug_is_contraindicated_with_is_not_its_class():
    rows = [
        {"className": "Phosphodiesterase 5 Inhibitors", "rela": "CI_MoA"},
        {"className": "Nitrates", "rela": "has_Chemical_Structure"},
    ]
    assert list(ddi.class_terms(rows)) == ["nitrate"]


def test_statin_is_not_found_in_nystatin():
    assert ddi._mentions("Nystatin is not absorbed.", ["statin"]) is None
    assert ddi._mentions("Avoid statins.", ["statin"]) == "statin"


def test_a_figure_caption_is_not_a_statement():
    answer = label(
        brand_name="Drug X",
        generic_name="DRUGX",
        boxed_warning="Figure 3: Event rates. All patients received aspirin.",
    )
    answer["results"][0]["boxed_warning"] = [
        "Figure 3: Event rates with aspirin in the study"
    ]
    assert not read(answer, "boxed_warning", drug("drugx"), drug("aspirin"))[
        "statements"
    ]


def test_sentences_that_differ_in_a_denial_are_not_merged():
    base = {"group": "named", "drug": "x", "labels": 1}
    items = [
        {**base, "sentence": "Use of this drug with aspirin is contraindicated."},
        {**base, "sentence": "Use of this drug with aspirin is not contraindicated."},
        {**base, "sentence": "Use of this drug with aspirin is contraindicated (4)."},
    ]
    merged = ddi.merge_repeats(items, {})
    assert [item["labels"] for item in merged] == [2, 1]


# --- sources that fail -------------------------------------------------------


def failing(tool_name, drug_name=None):
    def call(name, arguments):
        if name == tool_name and drug_name in (None, arguments.get("drug_name")):
            return {"status": "error", "error": "HTTP 503"}
        return recorded(name, arguments)

    return call


def test_the_first_line_says_that_a_source_failed():
    finding = ddi.collect(
        failing(CONTRAINDICATIONS, "gemfibrozil"), "lovastatin", "gemfibrozil"
    )
    assert [f["source"] for f in finding["failed"]] == [
        "FDA label, gemfibrozil, Contraindications"
    ]
    first = ddi.to_markdown(finding).splitlines()[0]
    assert "INCOMPLETE" in first and "gemfibrozil, Contraindications" in first


def test_a_failure_belongs_to_one_pair_only():
    broken = ddi.collect(
        failing(CONTRAINDICATIONS, "gemfibrozil"), "lovastatin", "gemfibrozil"
    )
    assert broken["failed"]
    clean = ddi.collect(recorded, "sildenafil", "nitroglycerin")
    assert clean["failed"] == []
    assert "INCOMPLETE" not in ddi.to_markdown(clean)


def test_an_exception_is_a_failed_source():
    def call(name, arguments):
        if name == ddi.DRUGBANK:
            raise ConnectionError("no route")
        return recorded(name, arguments)

    finding = ddi.collect(call, "sildenafil", "nitroglycerin")
    assert any("DrugBank" in f["source"] for f in finding["failed"])
    assert finding["named"], "the labels are still read"


def test_no_label_is_an_answer_and_not_a_failure():
    def call(name, arguments):
        return NOT_FOUND if name == CONTRAINDICATIONS else recorded(name, arguments)

    finding = ddi.collect(call, "sildenafil", "nitroglycerin")
    assert finding["failed"] == []
    assert any(s["status"] == "no label with this section" for s in finding["sources"])


def test_nothing_found_is_said_to_be_no_finding_of_safety():
    def call(name, arguments):
        if name == "RxNorm_get_drug_names":
            return {"status": "error", "error": "No RXCUI found for drug name: x"}
        if name == ddi.DRUGBANK:
            return {"status": "success", "data": {"results": []}}
        return NOT_FOUND

    report = ddi.to_markdown(ddi.collect(call, "notadrugxyz", "zzfakedrug"))
    assert "No source knows the name notadrugxyz" in report
    assert "not a finding of safety" in report


# --- what the reader is told beside a sentence -------------------------------


@pytest.mark.parametrize(
    "pair",
    [
        ("aspirin", "acetylsalicylic acid"),
        ("acetylsalicylic acid", "aspirin"),
        ("Tylenol", "paracetamol"),
    ],
)
def test_two_names_of_one_drug_are_said_to_be_one(pair):
    finding = ddi.collect(recorded, *pair)
    assert finding["same_drug"]
    report = ddi.to_markdown(finding)
    assert f"{pair[0]} and {pair[1]} are one drug" in report
    assert "not a finding of safety" in report.replace("\n", " ")
    assert "None of the sources read" not in report, "no label was read"


def test_a_brand_that_holds_the_other_drug_is_said_to():
    finding = ddi.collect(recorded, "Entresto", "valsartan")
    assert not finding["same_drug"]
    assert finding["in_both"] == ["valsartan"]
    assert "Entresto and valsartan both contain valsartan" in ddi.to_markdown(finding)
    assert finding["products_with_both"] == []


def test_two_unknown_names_are_not_one_drug():
    def call(name, arguments):
        return {"status": "error", "error": "No RXCUI found for drug name: x"}

    assert not ddi.collect(call, "zzfakedrug", "zzfakedrug")["same_drug"]


def test_a_class_sentence_tells_which_other_drug_it_names():
    finding = ddi.collect(recorded, "lovastatin", "gemfibrozil")
    (item,) = [i for i in finding["class"] if "with simvastatin is" in i["sentence"]]
    assert item["also_names"] == ["simvastatin"]
    assert "; this sentence also names simvastatin" in ddi.to_markdown(finding)
    # The pair itself is no other drug.
    assert not {"lovastatin", "gemfibrozil"} & {
        name for i in finding["class"] for name in i["also_names"]
    }


# After a table of the clarithromycin label (openFDA, December 2026), shortened.
STATINS = (
    "Lipid-lowering agents: Lovastatin Simvastatin Atorvastatin Pravastatin"
    " Fluvastatin Contraindicated Use With Caution No Dose Adjustment"
)
STATINS_HTML = (
    "<table><tr><td>Lipid-lowering agents:</td></tr><tr>"
    '<td align="left"><paragraph>Lovastatin</paragraph>\n'
    "<paragraph>Simvastatin</paragraph></td><td>Atorvastatin\n  Pravastatin</td>"
    "<td>Fluvastatin</td></tr><tr><td>Contraindicated</td>"
    "<td>Use With Caution</td><td>No Dose Adjustment</td></tr></table>"
)
STATINS_ROWS = (
    "Lipid-lowering agents:\nLovastatin Simvastatin | Atorvastatin Pravastatin |"
    " Fluvastatin\nContraindicated | Use With Caution | No Dose Adjustment"
)


@pytest.mark.parametrize("table", [STATINS_HTML, STATINS_ROWS])
def test_a_table_printed_as_one_line_is_marked(table):
    answer = label(
        generic_name="CLARITHROMYCIN",
        drug_interactions=f"{STATINS} . Atorvastatin was studied with clarithromycin.",
        drug_interactions_table=table,
    )
    flat, prose = read(
        answer, "drug_interactions", drug("clarithromycin"), drug("atorvastatin")
    )["statements"]
    assert "Contraindicated Use With Caution" in flat["sentence"]
    assert flat["table"] == (
        "drug_interactions_table in the answer of FDA_get_drug_interactions_by_drug_name"
    )
    assert not prose["table"]


def test_text_that_stays_in_one_cell_is_not_marked():
    """'Intervention:' and the cell beside it read the same on one line."""
    row = (
        "Intervention: | Concomitant use of pimozide and sertraline is contraindicated."
    )
    said = (
        "Intervention: Concomitant use of pimozide and sertraline is contraindicated."
    )
    assert not ddi.across_table_cells(said, [row])
    assert ddi.across_table_cells(
        "Digoxin 70% NA Measure levels", "Digoxin | 70% | NA | Measure levels"
    )


# --- no verdict anywhere -----------------------------------------------------

VERDICTS = (
    "do not combine",
    "may be used",
    "risk score",
    "risk_score",
    "major",
    "moderate risk",
    "severity:",
)


@pytest.mark.parametrize(
    "pair", [("lovastatin", "gemfibrozil"), ("citalopram", "pimozide")]
)
def test_the_report_adds_no_words_of_its_own_on_severity(pair):
    finding = ddi.collect(recorded, *pair)
    own_words = "\n".join(
        line
        for line in ddi.to_markdown(finding).lower().splitlines()
        if not line.startswith(">")
    )
    for verdict in (*VERDICTS, "contraindicated"):
        assert verdict not in own_words


@pytest.mark.parametrize(
    "name", ["ddi_sources.py", "ddi_pipeline.py", "ddi_working_example.py"]
)
def test_no_script_scores_or_grades(name):
    source = (SKILL / name).read_text("utf-8").lower()
    for verdict in VERDICTS:
        assert verdict not in source, f"{name}: {verdict}"


def test_the_pipeline_reports_counts_as_counts_and_unknown_as_unknown(tmp_path):
    pytest.importorskip("tooluniverse")
    import sys

    sys.path.insert(0, str(SKILL))
    try:
        pipeline = _load("ddi_pipeline")
    finally:
        sys.path.remove(str(SKILL))

    class Engine:
        def run(self, call):
            name, arguments = call["name"], call["arguments"]
            if name == "PubMed_search_articles":
                return {"status": "error", "error": "HTTP 500"}
            if name == "OpenFDA_search_drug_events":
                return {"data": {"meta": {"results": {"total": 4021}}}}
            if name == pipeline.PHARMACOLOGY:
                return {"data": {"results": []}}
            return recorded(name, arguments)

    path = tmp_path / "report.md"
    finding = pipeline.DDIAnalyzer(Engine()).analyze(
        "sildenafil", "nitroglycerin", path
    )
    report = path.read_text("utf-8")
    assert report.splitlines()[0].startswith("**INCOMPLETE")
    assert "PubMed" in report.splitlines()[0]
    assert finding["counts"]["articles"] is None
    assert "PubMed: not known" in report
    assert "4021 reports list both drugs" in report


def test_the_two_copies_of_the_pipeline_are_the_same():
    assert (SKILL / "ddi_pipeline.py").read_text() == (
        SKILL / "python_implementation.py"
    ).read_text()
