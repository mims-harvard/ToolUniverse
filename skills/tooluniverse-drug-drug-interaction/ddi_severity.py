"""Reading the sources for a drug pair, and saying what they state.

Two rules this module exists to keep:

1. DrugBank's ``interacting_drugs`` is a 25-entry window in raw database order.
   Sildenafil has 1,193 interactions, so reading the window and concluding "not
   listed" is wrong. Ask with ``nested_contains`` for the partner, in both
   directions, under every name the partner goes by.

2. The severity comes from what a source says -- a contraindication or boxed
   warning in a label, DrugBank's own wording -- never from how many articles or
   adverse-event reports were counted. With no source for the severity, the
   verdict is SEVERITY_NOT_STATED, not a middling guess.

The functions here take answers that were already fetched, so they can be
driven by recorded answers in a test.
"""

import re

# Verdicts, strongest first.
CONTRAINDICATED = "CONTRAINDICATED"
BOXED_WARNING = "BOXED WARNING"
DOCUMENTED = "DOCUMENTED INTERACTION"
NOT_STATED = "SEVERITY NOT STATED BY THE SOURCES"

# A label often names the partner's class instead of the partner. These are the
# words to look for alongside the drug's own names; each entry is a drug (or a
# fragment of its name) and the class wording its partners' labels use.
CLASS_TERMS = {
    "nitroglycerin": ["nitrate", "nitrite", "nitric oxide donor"],
    "isosorbide": ["nitrate", "nitrite", "nitric oxide donor"],
    "amyl nitrite": ["nitrate", "nitrite", "nitric oxide donor"],
    "sildenafil": ["pde5 inhibitor", "phosphodiesterase type 5"],
    "tadalafil": ["pde5 inhibitor", "phosphodiesterase type 5"],
    "vardenafil": ["pde5 inhibitor", "phosphodiesterase type 5"],
    "phenelzine": ["monoamine oxidase inhibitor", "mao inhibitor", "maoi"],
    "tranylcypromine": ["monoamine oxidase inhibitor", "mao inhibitor", "maoi"],
    "isocarboxazid": ["monoamine oxidase inhibitor", "mao inhibitor", "maoi"],
    "selegiline": ["monoamine oxidase inhibitor", "mao inhibitor", "maoi"],
    "linezolid": ["monoamine oxidase inhibitor", "mao inhibitor", "maoi"],
    "ketoconazole": ["cyp3a4 inhibitor", "cyp3a inhibitor", "azole antifungal"],
    "itraconazole": ["cyp3a4 inhibitor", "cyp3a inhibitor", "azole antifungal"],
    "clarithromycin": ["cyp3a4 inhibitor", "cyp3a inhibitor", "macrolide"],
    "erythromycin": ["cyp3a4 inhibitor", "cyp3a inhibitor", "macrolide"],
    "ritonavir": ["cyp3a4 inhibitor", "cyp3a inhibitor", "protease inhibitor"],
    "fluoxetine": ["serotonin reuptake inhibitor", "ssri", "serotonergic"],
    "sertraline": ["serotonin reuptake inhibitor", "ssri", "serotonergic"],
    "paroxetine": ["serotonin reuptake inhibitor", "ssri", "serotonergic"],
    "sumatriptan": ["triptan", "5-ht1 agonist", "serotonergic"],
    "warfarin": ["anticoagulant", "vitamin k antagonist"],
    "simvastatin": ["statin", "hmg-coa reductase inhibitor"],
    "lovastatin": ["statin", "hmg-coa reductase inhibitor"],
    "atorvastatin": ["statin", "hmg-coa reductase inhibitor"],
    "rifampin": ["cyp3a4 inducer", "cyp3a inducer", "rifamycin"],
    "methotrexate": ["folate antagonist", "antifolate"],
    "ibuprofen": ["nsaid", "nonsteroidal anti-inflammatory"],
    "naproxen": ["nsaid", "nonsteroidal anti-inflammatory"],
    "aspirin": ["nsaid", "salicylate"],
}

# Wording a source uses when it states a severity itself.
_SEVERITY_WORDS = (
    "contraindicated",
    "should not be",
    "must not be",
    "do not",
    "avoid",
    "fatal",
    "life-threatening",
    "death",
    "serious",
    "severe",
    "increased",
    "reduced",
    "monitor",
)


def partner_terms(name, synonyms=()):
    """Every word a source might use for this drug: its name, the synonyms a
    tool gave for it, and the class wording from CLASS_TERMS."""
    terms = []
    for candidate in [name, *synonyms]:
        candidate = (candidate or "").strip().lower()
        if candidate and candidate not in terms:
            terms.append(candidate)
        # Synonym lists carry dose forms ("Viagra 100 MG Oral Tablet"); a label
        # writes the first word of such a string, so add it as well.
        head = candidate.split(" ")[0] if candidate else ""
        if len(head) > 3 and head.isalpha() and head not in terms:
            terms.append(head)
    for key, classes in CLASS_TERMS.items():
        if any(key in term for term in terms):
            for word in classes:
                if word not in terms:
                    terms.append(word)
    return terms


def drugbank_matches(answer, terms):
    """The interacting-drug entries of a DrugBank answer that name the partner.

    Returns (entries, note). note describes the window: whether the answer was
    cut, and how many interactions the record holds in total, so a caller can
    say "asked for the partner" rather than "read the first 25".
    """
    results = ((answer or {}).get("data") or {}).get("results") or []
    if not results:
        return [], {"searched": False, "reason": "no DrugBank record matched"}
    record = results[0]
    entries = record.get("interacting_drugs") or []
    matched = []
    for entry in entries:
        haystack = " ".join(
            str(entry.get(key, "")) for key in ("id", "name", "description")
        ).lower()
        if any(term in haystack for term in terms):
            matched.append(entry)
    return matched, {
        "searched": True,
        "drug_name": record.get("drug_name"),
        "total_interactions": record.get("interacting_drugs_total_count"),
        "shown": record.get("interacting_drugs_shown_count", len(entries)),
        "truncated": record.get("interacting_drugs_truncated"),
        "matching_count": record.get("interacting_drugs_matching_count"),
    }


def _sentences(text):
    return [part.strip() for part in re.split(r"(?<=[.;])\s+", text) if part.strip()]


def label_mentions(answer, section_key, terms):
    """Sentences of one label section that name the partner or its class.

    `answer` is what an FDA_get_<section>_by_drug_name tool returned:
    {"meta": ..., "results": [{"<section_key>": ["text", ...], ...}]}.
    Several products share a drug name, so every result is read.
    """
    found = []
    for product in (answer or {}).get("results") or []:
        texts = product.get(section_key) or []
        if isinstance(texts, str):
            texts = [texts]
        brands = product.get("openfda.brand_name") or []
        brand = brands[0] if brands else None
        for text in texts:
            for sentence in _sentences(text):
                lowered = sentence.lower()
                if any(term in lowered for term in terms):
                    found.append({"sentence": sentence, "brand": brand})
                    break  # one sentence per text is enough to cite
    return found


def states_severity(sentence):
    """Does this sentence say something about severity, or only mention the drug?"""
    lowered = sentence.lower()
    return any(word in lowered for word in _SEVERITY_WORDS)


def classify(
    drug_a,
    drug_b,
    drugbank_entries=(),
    contraindications=(),
    boxed_warnings=(),
    label_interactions=(),
):
    """The verdict, and the statements it rests on.

    Every statement carries the source it came from. Nothing here looks at a
    count of articles or adverse-event reports.
    """
    statements = []
    for hit in contraindications:
        statements.append(
            {
                "statement": hit["sentence"],
                "source": f"FDA label for {hit['drug']}, Contraindications",
            }
        )
    for hit in boxed_warnings:
        statements.append(
            {
                "statement": hit["sentence"],
                "source": f"FDA label for {hit['drug']}, Boxed warning",
            }
        )
    for hit in label_interactions:
        statements.append(
            {
                "statement": hit["sentence"],
                "source": f"FDA label for {hit['drug']}, Drug interactions",
            }
        )
    for entry in drugbank_entries:
        statements.append(
            {
                "statement": entry.get("description", ""),
                "source": f"DrugBank {entry.get('id', '')} ({entry.get('name', '')})",
            }
        )

    if contraindications:
        verdict = CONTRAINDICATED
    elif boxed_warnings:
        verdict = BOXED_WARNING
    elif label_interactions or drugbank_entries:
        verdict = DOCUMENTED
    else:
        verdict = NOT_STATED

    return {
        "pair": [drug_a, drug_b],
        "verdict": verdict,
        "statements": statements,
        # True when at least one statement says something about severity rather
        # than only naming the other drug.
        "severity_stated": any(
            states_severity(item["statement"]) for item in statements
        ),
    }


def verdict_sentence(finding):
    """One line for a report, in the sources' own terms."""
    verdict = finding["verdict"]
    if verdict == NOT_STATED:
        return (
            "Severity not stated by the sources consulted; read the label for "
            "both drugs before combining them. The absence of an entry is not "
            "a finding of safety."
        )
    first = finding["statements"][0]
    if verdict == CONTRAINDICATED:
        lead = "Contraindicated by a label"
    elif verdict == BOXED_WARNING:
        lead = "Named in a boxed warning"
    else:
        lead = "A documented interaction"
    return f"{lead}: \"{first['statement']}\" ({first['source']})"
