#!/usr/bin/env python3
"""The tool calls behind a drug-drug interaction question, one at a time.

ddi_pipeline.py does all of this and writes the report. This file shows the
single calls and the shape of each answer. It prints what the sources say and
judges nothing.
"""

from tooluniverse import ToolUniverse

DRUGBANK = "drugbank_get_drug_interactions_by_drug_name_or_id"
CONTRAINDICATIONS = "FDA_get_contraindications_by_drug_name"
FAERS = "OpenFDA_search_drug_events"


def show_pair(tu, drug_a, drug_b):
    def call(name, **arguments):
        answer = tu.run({"name": name, "arguments": arguments})
        if isinstance(answer, dict) and answer.get("status") == "error":
            print(f"  FAILED or no entry, {name}: {answer.get('error')}")
            return {}
        return answer

    print(f"\n{drug_a} + {drug_b}")

    print("\n1. RxNorm: the names of each drug")
    for drug in (drug_a, drug_b):
        # The answer is the record itself, without a status/data wrapper.
        answer = call("RxNorm_get_drug_names", drug_name=drug)
        print(f"  {drug}: {answer.get('names')}")

    print("\n2. RxClass: the classes of the second drug")
    # Rows with a rela of ci_... are what the drug is contraindicated WITH. The
    # answer is a page: metadata.next_offset gives the start of the next one.
    answer = call(
        "RxClass_get_drug_classes", drug_name=drug_b, rela_source="ALL", limit=200
    )
    classes = {
        row["className"]
        for row in answer.get("data") or []
        if (row.get("rela") or "").lower() in ("has_epc", "has_moa")
    }
    for name in sorted(classes):
        print(f"  {name}")

    print("\n3. DrugBank, in both directions")
    for drug, partner in ((drug_a, drug_b), (drug_b, drug_a)):
        # interacting_drugs is a window of 25 in database order (sildenafil has
        # 1,193), so ask for the partner by name. The match is a substring:
        # compare the whole name.
        answer = call(
            DRUGBANK, query=drug, exact_match=True, limit=1, nested_contains=partner
        )
        results = (answer.get("data") or {}).get("results") or [{}]
        for entry in results[0].get("interacting_drugs") or []:
            if entry["name"].lower() == partner.lower():
                print(f"  {drug}: {entry['description']}")

    print("\n4. The Contraindications section of each label")
    for drug in (drug_a, drug_b):
        answer = call(CONTRAINDICATIONS, drug_name=drug, limit=3)
        for row in answer.get("results") or []:
            text = " ".join(row.get("contraindications") or [])
            # Many records carry no openfda name; the text then says which drug.
            name = (row.get("openfda.brand_name") or ["label without a name"])[0]
            print(f"  {name}: {text[:300]}")

    print("\n5. FAERS: a count, which says nothing on severity")
    search = " AND ".join(
        f'patient.drug.medicinalproduct:"{drug}"' for drug in (drug_a, drug_b)
    )
    answer = call(FAERS, search=search, limit=1)
    meta = ((answer.get("data") or {}).get("meta") or {}).get("results") or {}
    print(f"  {meta.get('total', 'unknown number of')} reports list both drugs")


def main():
    tu = ToolUniverse()
    tu.load_tools(
        include_tools=[
            "RxNorm_get_drug_names",
            "RxClass_get_drug_classes",
            DRUGBANK,
            CONTRAINDICATIONS,
            FAERS,
        ]
    )
    show_pair(tu, "warfarin", "amoxicillin")
    show_pair(tu, "simvastatin", "ketoconazole")


if __name__ == "__main__":
    main()
