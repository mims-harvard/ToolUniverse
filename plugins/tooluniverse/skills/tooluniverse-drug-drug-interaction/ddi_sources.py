"""Collect what the sources say about a drug pair, sentence by sentence.

This module finds sentences; it does not judge them. A matched word says that a
sentence mentions a drug or a class, not what the sentence means: "do not use
dextromethorphan with an MAOI" stands in the label of a cold remedy that also
holds pseudoephedrine, and says nothing about pseudoephedrine. So there is no
verdict here, no severity and no score. The reader gets the full sentences in
groups, each with its source:

* ``named``: the sentence names the partner itself (its name, a brand, or an
  RxNorm ingredient).
* ``class``: the sentence names a class that RxClass puts the partner in. The
  reader has to check whether it applies.
* ``open``: the sentence names a class of drugs, and no source read here says
  whether the partner belongs to it. RxClass has gaps: it lists no enzyme role
  for posaconazole, a strong CYP3A4 inhibitor.

A sentence that denies an interaction is shown like any other. The label of a
product that contains both drugs is no source on the pair; such products are
listed by name. A source that failed is listed as failed, apart from one that
answered with nothing.
"""

import difflib
import re

SECTIONS = {
    # answer field: (tool, name of the section)
    "contraindications": (
        "FDA_get_contraindications_by_drug_name",
        "Contraindications",
    ),
    "boxed_warning": ("FDA_get_boxed_warning_info_by_drug_name", "Boxed Warning"),
    "drug_interactions": (
        "FDA_get_drug_interactions_by_drug_name",
        "Drug Interactions",
    ),
    # Labels of over-the-counter products have none of the three above.
    "do_not_use": ("FDA_get_do_not_use_info_by_drug_name", "Do Not Use"),
    "warnings": ("FDA_get_warnings_by_drug_name", "Warnings"),
}
DRUGBANK = "drugbank_get_drug_interactions_by_drug_name_or_id"
LABELS_ASKED = 25
LABELS_READ = 5
# ATC names nearly 3000 drugs. In the label sentences read, these names stand for
# something else: a transmitter, a hormone, a laboratory value, a food, a salt.
NOT_A_DRUG = set(
    "glucose alcohol ethanol water oxygen air norepinephrine dopamine aldosterone"
    " galactose lactase caffeine methionine tromethamine".split()
) | {"nitric oxide", "angiotensin ii"}

# Other spellings of a class name. That a drug belongs to the class always
# comes from RxClass, never from here.
SPELLINGS = {
    "monoamine oxidase inhibitor": ["maoi", "mao inhibitor"],
    "selective serotonin reuptake inhibitor": ["ssri"],
    "serotonin and norepinephrine reuptake inhibitor": ["snri"],
    "tricyclic antidepressant": ["tca"],
    "serotonin 1b receptor agonist": ["triptan", "5 ht 1 agonist", "5 ht1 agonist"],
    "angiotensin 2 receptor blocker": [
        "arb",
        "angiotensin receptor blocker",
        "angiotensin ii receptor blocker",
        "angiotensin receptor antagonist",
    ],
    "angiotensin converting enzyme inhibitor": ["ace inhibitor", "acei"],
    "beta adrenergic blocker": ["beta blocker", "beta adrenergic blocking agent"],
    "nonsteroidal antiinflammatory drug": ["nsaid"],
    "nonsteroidal antiinflammatory analgesic": [
        "nsaid",
        "nonsteroidal antiinflammatory drug",
        "nonsteroidal antiinflammatory agent",
    ],
    "immune suppressant": ["immunosuppressant", "immunosuppressive"],
    "hmg coa reductase inhibitor": ["statin"],
    "phosphodiesterase 5 inhibitor": [
        "pde5 inhibitor",
        "pde 5 inhibitor",
        "phosphodiesterase type 5 inhibitor",
    ],
}
_ROLE = re.compile(r"^(.+) (inhibitor|inducer|antagonist|agonist|blocker|donor)$")
# Relations that mean "this drug is a member of the class". RxClass also returns
# ci_moa, ci_chemclass and ci_with: what the drug is contraindicated WITH.
_MEMBER = {
    "has_epc",
    "has_moa",
    "has_chemical_structure",
    "isa_disposition",
    "has_vaclass",
}
# "Enzyme inhibitors" also stands in "angiotensin-converting enzyme inhibitors".
_TOO_WIDE = {"antiinfective", "enzyme inhibitor"}
# Words of enzyme and transporter roles, in normalised text.
_ENZYME = re.compile(
    r"\b(?:cyp\w*|p gp|p glycoprotein|oatp\w*|oat\d|bcrp|resistance protein|ugt\w*"
    r"|glucuronosyltransferase|transporter)\b"
)
_ENZYME_ROLE = re.compile(r"\b(?:inhibitor|inducer|substrate)\b")
# RxClass has no class "serotonergic", and many labels warn of such drugs.
_SEROTONERGIC = re.compile(r"\bserotonergic (?:drug|agent|medication|medicine)\b")
# "Posaconazole is a strong CYP3A4 inhibitor", in the label of posaconazole.
_IS_A_ROLE = (
    r"(?:\w+ ){0,3}is (?:also )?an? (?:\w+ ){0,3}(?:inhibitor|inducer|substrate)"
    r"(?: of)?\b"
)
_CLASS_WORD = re.compile(
    r"\b(?:\w*(?:inhibitor|inducer|agonist|antagonist|blocker|depressant|suppressant"
    r"|suppressive|hypnotic|diuretic|anticoagulant|opioid|steroid|vaccine)|supplement"
    r"|maoi|ssri|snri|tca|nsaid|arb|acei|triptan|statin|nitrate|antidepressant)\b"
)
_TOGETHER = re.compile(
    r"\b(?:concomitant\w*|concurrent\w*|coadminist\w*|combin\w*|taking|receiving"
    r"|used? (?:of \w+ )?with|together)\b"
)
_WITH_OTHERS = re.compile(
    _TOGETHER.pattern + r"|\b(?:other|another|with|when (?:used|given))\b"
)
# Sections where every class of drugs is worth a question.
_STRICT = ("contraindications", "boxed_warning", "do_not_use")
_ABBREVIATION = re.compile(
    r"(?:\b(?:e\.g|i\.e|vs|etc|dr|no|approx|incl|fig|sec|ref|resp|st)|\b[A-Z])\.$", re.I
)


def _singular(word):
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def normalise(text):
    """Lower case, no punctuation, singular words, one spelling per word."""
    text = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    text = " ".join(_singular(word) for word in text.split())
    text = re.sub(r"\b(?:cytochrome p ?450|cyp ?450|cyp) (?=\d)", "cyp", text)
    text = re.sub(r"\b(co) (?=administ)", r"\1", text)
    return re.sub(r"\b(anti|non|re) (?=[a-z]{4})", r"\1", text)


def _mentions(sentence, terms):
    """The first of these terms that stands in the sentence as whole words."""
    haystack = f" {normalise(sentence)} "
    return next((term for term in terms if term and f" {term} " in haystack), None)


def sentences(text):
    """Full sentences. Not split inside brackets or after an abbreviation."""
    text = " ".join(str(text or "").split())
    found, start, depth = [], 0, 0
    for index, char in enumerate(text):
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(depth - 1, 0)
        elif char in ".!?" and depth == 0:
            rest = text[index + 1 :]
            if not re.match(r"\s+[A-Z0-9•*(\[\"“-]", rest):
                continue
            if _ABBREVIATION.search(text[start : index + 1]):
                continue
            # "... in any form. ( 4.1 , 7.1 ) Next sentence": the numbers belong
            # to the sentence before them.
            numbers = re.match(r"\s*\((?:see\b[^()]*|[\d.,\s]+)\)", rest)
            end = index + 1 + (numbers.end() if numbers else 0)
            found.append(text[start:end].strip())
            start = end
    tail = text[start:].strip()
    return [part for part in [*found, tail] if part]


def _words(text):
    return re.findall(r"[^\W_]+", text.lower())


def across_table_cells(sentence, table):
    """Whether a sentence runs through several cells of the section's table.

    openFDA prints a table in the section's text as one line, so the row and
    the column a word stood in are lost. The table itself is another field, as
    HTML or as rows with " | " between the cells.
    """
    words, cells, number = [], [], 0
    text = "\n".join(table) if isinstance(table, list) else str(table or "")
    if re.search(r"<t[dr]\b", text):
        text = re.sub(r"\s*\n\s*", " ", text)
        text = re.sub(r"<(?:td|th|tr|caption)\b[^>]*>", "\n", text)
        text = re.sub(r"<[^>]*>|&#?\w+;", " ", text)
    for cell in re.split(r"\||\n", text):
        found = _words(cell)
        words += found
        cells += [number] * len(found)
        # "Intervention:" and the text beside it read the same on one line.
        number += not cell.rstrip().endswith(":")
    size = 4
    runs = {
        tuple(words[k : k + size])
        for k in range(len(words) - size + 1)
        if cells[k] != cells[k + size - 1]
    }
    said = _words(sentence)
    return any(tuple(said[k : k + size]) in runs for k in range(len(said) - size + 1))


# --- who the drug is ---------------------------------------------------------


def drug_names(given, answer):
    """(names, ingredients) from RxNorm_get_drug_names, the given name first.

    A combination brand has several ingredients (Entresto: sacubitril,
    valsartan).
    """
    answer = answer if isinstance(answer, dict) else {}
    ingredients = [
        c["name"]
        for c in answer.get("concepts") or []
        if c.get("tty") == "IN" and c.get("name")
    ]
    names = []
    for name in [given, *ingredients, *(answer.get("names") or [])]:
        if not name or name.lower() in map(str.lower, names):
            continue
        if name == given or "/" not in name:
            names.append(name)
    return names, ingredients or [given]


def ingredients_of_brand(brand, answer):
    """A brand RxNorm does not know (Paxlovid), read from its own label."""
    for row in (answer or {}).get("results") or []:
        if normalise(brand) in map(normalise, row.get("openfda.brand_name") or []):
            return _ingredients(_first(row.get("openfda.generic_name")).lower())
    return []


def class_terms(rows):
    """{term to look for: "class name (source)"} from RxClass rows.

    Rows of combination products are left out: their classes belong to the
    other ingredient.
    """
    terms = {}
    for row in rows or []:
        relation = str(row.get("rela") or "").lower()
        source = row.get("relaSource") or ""
        if relation not in _MEMBER and source not in ("ATC", "ATCPROD"):
            continue
        name = row.get("className") or ""
        if " / " in (row.get("drugName") or "") or re.search(
            r"combination|^other\b", name, re.I
        ):
            continue
        head = re.sub(r"-containing product$", "", name.split(",")[0])
        term = normalise(re.sub(r"\bexcl\..*", "", head))
        if len(term) < 5 or term in _TOO_WIDE:
            continue
        variants = [term, *SPELLINGS.get(term, [])]
        # CYP3A4 belongs to CYP3A, and labels use either.
        family = re.sub(r"\b(cyp\d[a-z])\d+\b", r"\1", term)
        variants += [family] if family != term else []
        for variant in list(variants):
            role = _ROLE.match(variant)
            if role:
                variants.append(f"{role.group(2)} of {role.group(1)}")
        for variant in variants:
            terms.setdefault(variant, f"{name} (RxClass, {source})")
    return terms


# --- reading one answer ------------------------------------------------------


def _first(value):
    return (value[0] if value else "") if isinstance(value, list) else (value or "")


def _ingredients(generic):
    parts = re.split(r",|;|/|&|\band\b", generic, flags=re.I)
    return [part.strip() for part in parts if part.strip()]


def pick_labels(answer, own_names, partner_names):
    """(labels to read, products that contain both drugs).

    Labels are products that hold only this drug if there are any, else
    combination products, else products openFDA does not identify. Each is
    (row, ingredients), with None for the ingredients of an unidentified one.
    """
    own = [normalise(name) for name in own_names]
    theirs = [normalise(name) for name in partner_names]
    single, combined, unknown, both = [], [], [], []
    for row in (answer or {}).get("results") or []:
        generic = _first(row.get("openfda.generic_name"))
        if not generic:
            contents = _first(row.get("spl_product_data_elements"))
            if _mentions(contents, own) and not _mentions(contents, theirs):
                unknown.append((row, None))
            continue
        brand = _first(row.get("openfda.brand_name"))
        if not _mentions(f"{generic} {brand}", own):
            continue
        parts = _ingredients(generic)
        if any(_mentions(part, theirs) for part in parts):
            both.append(f"{brand} ({', '.join(parts)})")
        elif len(parts) > 1 and not all(_mentions(part, own) for part in parts):
            combined.append((row, parts))
        else:
            single.append((row, parts))
    return (single or combined or unknown)[:LABELS_READ], both


def read_section(answer, field, drug, info, partner, partner_info):
    """What one label section says: statements, left out, products with both."""
    own = [normalise(name) for name in info["names"]]
    theirs = [normalise(name) for name in partner_info["names"]]
    classes = partner_info["classes"]
    role_known = any(_ENZYME.search(term) for term in classes)
    # With no class at all to look for, every section raises questions.
    strict = field in _STRICT or not classes
    section = SECTIONS[field][1]
    result = {
        "statements": [],
        "left_out": [],
        "unlisted_roles": [],
        "shared_class": [],
    }
    picked, result["both"] = pick_labels(answer, info["names"], partner_info["names"])
    result["labels"] = len(picked)
    for row, ingredients in picked:
        brand = _first(row.get("openfda.brand_name"))
        if ingredients is None:
            product = "a product openFDA does not identify"
        elif len(ingredients) > 1:
            product = f"{brand}, a combination of {', '.join(ingredients)}"
        else:
            product = brand
        others = [
            normalise(part) for part in ingredients or [] if not _mentions(part, own)
        ]
        # A label writes "dextromethorphan" where the ingredient list has
        # "dextromethorphan hydrobromide".
        others += [part.split()[0] for part in others]
        # "losartan potassium" is not a mention of potassium.
        salts = sorted(
            {normalise(part) for part in ingredients or [] if _mentions(part, own)},
            key=len,
            reverse=True,
        )
        texts = row.get(field) or []
        for text in [texts] if isinstance(texts, str) else texts:
            for sentence in sentences(text):
                if re.match(r"Figure \d", sentence):
                    continue  # the caption of a chart, not a statement
                plain = f" {normalise(sentence)} "
                for salt in salts:
                    plain = plain.replace(f" {salt} ", " ")
                name = _mentions(plain, theirs)
                term = None if name else _mentions(plain, classes)
                enzyme = _ENZYME.search(plain) and _ENZYME_ROLE.search(plain)
                serotonergic = _SEROTONERGIC.search(plain)
                rest = plain
                # "Antidepressants increased the risk ..." is about the drug
                # itself; "other MAO inhibitors" is about its partners.
                for own_class in info["classes"]:
                    rest = re.sub(rf"(?<! other) {own_class} ", " ", rest)
                role = None
                if name:
                    group, note = "named", None
                    heading = f"Named in the {section} section of the {drug} label"
                elif term:
                    if term in info["classes"] and not _WITH_OTHERS.search(plain):
                        # "NSAIDs can cause ulcers", in the label of an NSAID.
                        result["shared_class"].append(sentence)
                        continue
                    group, note = "class", classes[term]
                    heading = f"Names a class; check whether it applies to {partner}"
                elif not partner_info["recognised"]:
                    continue  # nobody knows the name, so there is no question
                elif (
                    strict and _CLASS_WORD.search(rest) and _TOGETHER.search(rest)
                ) or (serotonergic or (enzyme and not role_known)):
                    if ingredients is None or others:
                        # The class may concern another ingredient.
                        result["left_out"].append(
                            {"sentence": sentence, "product": product}
                        )
                        continue
                    group, note = "open", None
                    if not strict:
                        role = "serotonergic"
                        if not serotonergic:
                            kind = _ENZYME.search(plain).group()
                            kind = re.sub(r"^(cyp\d[a-z])\d+$", r"\1", kind)
                            role = f"{kind} {enzyme.group()}"
                    heading = (
                        "Open question: names a class of drugs, and RxClass does not"
                        f" say whether {partner} belongs to it"
                    )
                else:
                    if enzyme:
                        result["unlisted_roles"].append(sentence)
                    continue
                # Of a product with other ingredients, a sentence that does not
                # name this one may be about another one.
                doubtful = group == "class" and others
                if (doubtful or _mentions(sentence, others)) and not _mentions(
                    sentence, own
                ):
                    result["left_out"].append(
                        {"sentence": sentence, "product": product}
                    )
                    continue
                result["statements"].append(
                    {
                        "group": group,
                        "sentence": sentence,
                        "source": f"FDA label for {drug} ({product}), {section}",
                        "heading": heading,
                        "class": note,
                        "labels": 1,
                        "drug": drug,
                        "role": role,
                        "table": across_table_cells(sentence, row.get(f"{field}_table"))
                        and f"{field}_table in the answer of {SECTIONS[field][0]}",
                    }
                )
    return result


def read_own_role(answer, field, drug, info):
    """What the labels of a drug say the drug itself is: an inhibitor, a substrate.

    Looks at every label in the answer, not only at the few read in full:
    only some posaconazole labels print "is a strong CYP3A4 inhibitor".
    """
    own = "|".join(re.escape(normalise(name)) for name in info["names"])
    pattern = re.compile(rf"\b(?:{own}) {_IS_A_ROLE}")
    found = []
    for row in answer.get("results") or []:
        product = f"{_first(row.get('openfda.generic_name'))} "
        product += _first(row.get("openfda.brand_name"))
        if not _mentions(product, [normalise(name) for name in info["names"]]):
            continue
        texts = row.get(field) or []
        for text in [texts] if isinstance(texts, str) else texts:
            found += [
                {"group": "own_role", "drug": drug, "sentence": sentence, "labels": 1}
                for sentence in sentences(text)
                if pattern.search(normalise(sentence))
            ]
    return found


def _bare(sentence, names):
    """A sentence without references, numbers and the product's own name."""
    text = re.sub(r"[(\[]\s*(?:see\b[^)\]]*|[\d.,\s]+)[)\]]", " ", sentence, flags=re.I)
    words = normalise(re.sub(r"[\d.]+", " ", text)).split()
    drop = {w for name in names for w in normalise(name).split()}
    drop |= {"tablet", "capsule", "table", "injection", "drug", "interaction"}
    drop |= {"contraindication", "warning"}
    return [word for word in words if word not in drop]


_NEGATIONS = {"no", "not", "without", "never", "nor", "neither", "cannot"}


def merge_repeats(statements, drugs):
    """One entry for a sentence that several labels print, one per open role.

    Labels of the same drug differ in the product name and the section numbers.
    Two sentences are one only if they are of one group and almost the same
    words, and deny the same number of times.
    """
    kept, roles = [], {}
    for item in statements:
        if item.get("role"):
            # Many sentences on "CYP3A4 inhibitors" raise one question.
            first = roles.setdefault((item["drug"], item["role"]), item)
            if first is not item:
                continue
        words = _bare(item["sentence"], drugs.get(item["drug"], {}).get("names", []))
        denials = sum(word in _NEGATIONS for word in words)
        for other, other_words, other_denials in kept:
            if (item["drug"], item["group"], denials) != (
                other["drug"],
                other["group"],
                other_denials,
            ) or not (0.85 < (len(words) + 1) / (len(other_words) + 1) < 1.18):
                continue
            match = difflib.SequenceMatcher(None, words, other_words, autojunk=False)
            if match.ratio() > 0.93:
                other["labels"] += item["labels"]
                break
        else:
            kept.append((dict(item), words, denials))
    return [item for item, _, _ in kept]


def read_drugbank(answer, drug, partner_names):
    """DrugBank's entries for the partner itself, by its whole name.

    "gabapentin enacarbil" is another drug than gabapentin.
    """
    results = ((answer or {}).get("data") or {}).get("results") or []
    record = results[0] if results else {}
    theirs = [normalise(name) for name in partner_names]
    return [
        {
            "group": "named",
            "sentence": entry.get("description") or "",
            "source": f"DrugBank, entry {entry.get('name')} ({entry.get('id')})"
            f" in the record of {record.get('drug_name')}",
            "heading": f"Named in DrugBank's interaction list for {drug}",
            "class": None,
            "labels": 1,
            "drug": drug,
        }
        for entry in record.get("interacting_drugs") or []
        if normalise(entry.get("name")) in theirs
    ]


# --- asking the sources ------------------------------------------------------


def _error(answer):
    """(kind, message): kind is None, "nothing" (no such entry) or "failed"."""
    if not isinstance(answer, dict):
        return "failed", f"unexpected answer: {str(answer)[:120]}"
    error = answer.get("error")
    if answer.get("status") != "error" and not error:
        return None, ""
    code = error.get("code") if isinstance(error, dict) else ""
    message = str(error.get("message") if isinstance(error, dict) else error)
    if code == "NOT_FOUND" or re.search(r"no (matches|rxcui) found", message, re.I):
        return "nothing", message
    return "failed", message


class _Sources:
    """Asks the tools and keeps one line per source, for one pair."""

    def __init__(self, call):
        self.call, self.lines, self._seen = call, [], {}

    def ask(self, label, tool, arguments, nothing="nothing under this name"):
        key = (tool, repr(sorted(arguments.items())))
        if key not in self._seen:
            try:
                answer = self.call(tool, arguments)
                self._seen[key] = (answer, *_error(answer))
            except Exception as error:  # a source that breaks must be reported
                text = f"{type(error).__name__}: {error}"
                self._seen[key] = ({}, "failed", text)
        answer, kind, message = self._seen[key]
        line = next((x for x in self.lines if x["source"] == label), None)
        if line is None:
            line = {"source": label, "status": "", "detail": ""}
            self.lines.append(line)
        if line["status"] != "failed":
            line["status"] = {None: "answered", "nothing": nothing}.get(kind, "failed")
            line["detail"] = message
        return (answer if kind is None else {}), line


def _identify(sources, drug):
    answer, line = sources.ask(
        f"RxNorm, {drug}",
        "RxNorm_get_drug_names",
        {"drug_name": drug},
        "does not know this name",
    )
    names, ingredients = drug_names(drug, answer)
    known = line["status"] == "answered"
    # For an ingredient (paracetamol) RxNorm lists brands, its own name first.
    contains = ingredients
    if ingredients == [drug] and answer.get("names"):
        contains = answer["names"][:1]
    if not known:
        tool, section = SECTIONS["contraindications"]
        answer, _ = sources.ask(
            f"FDA label, {drug}, {section}",
            tool,
            {"drug_name": drug, "limit": LABELS_ASKED},
        )
        found = ingredients_of_brand(drug, answer)
        if found:
            known, ingredients, contains = True, found, found
            names += [name for name in found if name not in names]

    rows = []
    for ingredient in ingredients if known else []:
        offset = 0
        while offset is not None:
            page, _ = sources.ask(
                f"RxClass, {ingredient}",
                "RxClass_get_drug_classes",
                {
                    "drug_name": ingredient,
                    "rela_source": "ALL",
                    "limit": 200,
                    "offset": offset,
                },
            )
            rows += page.get("data") or []
            offset = (page.get("metadata") or {}).get("next_offset") or None

    # DrugBank may use another name than RxNorm (Acetylsalicylic acid).
    records = []
    for ingredient in ingredients:
        others = [name for name in names if name not in ingredients]
        for name in [ingredient, *(others if len(ingredients) == 1 else [])][:4]:
            answer, line = sources.ask(
                f"DrugBank record, {ingredient}",
                DRUGBANK,
                {"query": name, "exact_match": True, "limit": 1},
            )
            results = (answer.get("data") or {}).get("results") or []
            if results:
                record = results[0].get("drug_name") or name
                records.append(record)
                if record.lower() not in map(str.lower, names):
                    names.append(record)
                break
            if line["status"] == "failed":
                break
            line["status"] = "no record under this name"
    similar = []
    if not known and not records:
        # Only offered to the reader: "zoster vaccine" is two vaccines.
        words = drug.split()
        for query in dict.fromkeys([drug, " ".join(words[:2]), words[0]]):
            answer, _ = sources.ask(
                f"DrugBank, names like {drug}",
                DRUGBANK,
                {"query": query, "exact_match": False, "limit": 10},
            )
            results = (answer.get("data") or {}).get("results") or []
            similar = [
                row["drug_name"]
                for row in results
                if normalise(words[0]) in normalise(row.get("drug_name"))
            ]
            if similar:
                break
    return {
        "names": names,
        "ingredients": ingredients,
        "contains": contains,
        "records": records,
        "recognised": known or bool(records),
        "similar": similar,
        "classes": class_terms(rows),
    }


def _ask_drugbank(sources, drug, info, partner, partner_info):
    found = []
    wanted = partner_info["records"] or partner_info["ingredients"]
    for record in info["records"]:
        for name in wanted:
            offset, entries = 0, []
            while offset is not None and not entries:
                answer, line = sources.ask(
                    f"DrugBank interactions of {record}, asked for {name}",
                    DRUGBANK,
                    {
                        "query": record,
                        "exact_match": True,
                        "limit": 1,
                        # interacting_drugs is a window in database order.
                        "nested_contains": name,
                        "nested_offset": offset,
                    },
                )
                entries = read_drugbank(answer, drug, partner_info["names"])
                results = (answer.get("data") or {}).get("results") or [{}]
                shown = results[0].get("interacting_drugs") or []
                total = results[0].get("interacting_drugs_matching_count") or 0
                offset = offset + len(shown) if shown else None
                if offset is not None and offset >= total:
                    offset = None
            if line["status"] == "answered":
                line["status"] = f"{len(entries)} entries for {partner}"
            found += entries
    return found


def _name_other_drugs(sources, statements, drugs):
    """Adds to each sentence on a class the drugs it names besides the pair.

    "Avoid ketoconazole and other strong CYP3A4 inhibitors" may be about the
    class or only about ketoconazole; the reader has to see that.
    """
    known = {}
    if statements:
        answer, _ = sources.ask(
            "RxClass, names of all drugs in ATC",
            "RxClass_get_class_members",
            {"class_id": "0", "rela_source": "ATC", "limit": 5000},
        )
        for member in answer.get("data") or []:
            known[normalise(member["name"])] = member["name"]
    pair = {normalise(name) for info in drugs.values() for name in info["names"]}
    longest = max((len(name.split()) for name in known), default=0)
    for item in statements:
        words = normalise(item["sentence"]).split()
        found = {
            known[name]: None
            for start in range(len(words))
            for size in range(1, longest + 1)
            if (name := " ".join(words[start : start + size])) in known
            and name not in pair | NOT_A_DRUG
        }
        item["also_names"] = list(found)


def collect(call, drug_a, drug_b):
    """Ask every source about the pair, in both directions.

    `call(tool_name, arguments)` returns the tool's answer. Everything recorded
    belongs to this pair; nothing is kept for the next one.
    """
    sources = _Sources(call)
    drugs = {drug: _identify(sources, drug) for drug in (drug_a, drug_b)}
    pairs = ((drug_a, drug_b), (drug_b, drug_a))
    contents = [
        {normalise(name): name for name in drugs[drug]["contains"]}
        if drugs[drug]["recognised"]
        else {}
        for drug in (drug_a, drug_b)
    ]
    in_both = [contents[0][name] for name in contents[0] if name in contents[1]]
    same_drug = bool(in_both) and contents[0].keys() == contents[1].keys()
    if same_drug:
        pairs = ()  # one drug under two names: there is no pair to ask about

    statements, left_out, both, unlisted, shared = [], [], [], [], []
    own_role = {drug_a: [], drug_b: []}
    # Contraindications of both labels come first, DrugBank last.
    for field, (tool, section) in SECTIONS.items():
        for drug, partner in pairs:
            answer, line = sources.ask(
                f"FDA label, {drug}, {section}",
                tool,
                {"drug_name": drug, "limit": LABELS_ASKED},
                "no label with this section",
            )
            read = read_section(
                answer,
                field,
                drug,
                drugs[drug],
                partner,
                drugs[partner],
            )
            if line["status"] == "answered":
                line["status"] = f"{read['labels']} labels read"
            statements += read["statements"]
            left_out += read["left_out"]
            both += [product for product in read["both"] if product not in both]
            unlisted += read["unlisted_roles"]
            shared += read["shared_class"]
            own_role[drug] += read_own_role(answer, field, drug, drugs[drug])
    for drug, partner in pairs:
        statements += _ask_drugbank(sources, drug, drugs[drug], partner, drugs[partner])

    statements = merge_repeats(statements, drugs)
    _name_other_drugs(sources, [s for s in statements if s["group"] == "class"], drugs)
    return {
        "pair": [drug_a, drug_b],
        "drugs": drugs,
        "same_drug": same_drug,
        "in_both": in_both,
        **{
            group: [s for s in statements if s["group"] == group]
            for group in ("named", "class", "open")
        },
        "left_out": left_out,
        "unlisted_roles": sorted(set(unlisted)),
        "shared_class": sorted(set(shared)),
        "own_role": {
            drug: [item["sentence"] for item in merge_repeats(said, drugs)]
            for drug, said in own_role.items()
        },
        # With an ingredient in common each product would seem to hold both.
        "products_with_both": [] if in_both else both,
        "sources": sources.lines,
        "failed": [s for s in sources.lines if s["status"] == "failed"],
    }


# --- writing it down ---------------------------------------------------------

NOTHING_FOUND = (
    "None of the sources read has a sentence that names this pair or a known class"
    " of either drug. That is not a finding of safety."
)
GROUPS = (
    ("named", "Sentences that name the other drug"),
    ("class", "Sentences that name a class the other drug belongs to"),
    ("open", "Open questions"),
)


def to_markdown(finding):
    """The sentences and their sources, for the reader to judge."""
    drug_a, drug_b = finding["pair"]
    lines = []
    if finding["failed"]:
        failed = "; ".join(s["source"] for s in finding["failed"])
        lines += [f"**INCOMPLETE. These sources failed: {failed}.**", ""]
    lines += [f"## What the sources say about {drug_a} + {drug_b}", ""]
    shared = ", ".join(finding["in_both"])
    if finding["same_drug"]:
        lines += [
            f"**{drug_a} and {drug_b} are one drug: {shared}.** The sources were"
            " not asked for an interaction of a drug with itself. That is not a"
            " finding of safety: taking both is taking the same drug twice.",
            "",
        ]
    else:
        lines += ["These are quotations, not a verdict. Read each one.", ""]
        if shared:
            lines += [
                f"**{drug_a} and {drug_b} both contain {shared}**, so taking both is"
                " taking it twice.",
                "",
            ]
    for drug, info in finding["drugs"].items():
        if not info["recognised"]:
            text = f"**No source knows the name {drug}.** Check the spelling."
            if info["similar"]:
                text += f" DrugBank has: {'; '.join(info['similar'])}. Ask again"
                text += " with the one that is meant."
            lines += [text, ""]
        elif not info["classes"]:
            text = f"RxClass gives no class for {drug}, so every class of drugs"
            text += " that the other label names is an open question."
            lines += [text, ""]
    if not (finding["named"] or finding["class"] or finding["same_drug"]):
        lines += [NOTHING_FOUND, ""]
    if finding["products_with_both"]:
        names = "; ".join(finding["products_with_both"])
        lines += [
            f"A product with both drugs exists: {names}. Its label is no source on"
            " whether the two interact and is not quoted.",
            "",
        ]
    for group, title in GROUPS:
        if not finding[group]:
            continue
        lines += [f"### {title}", ""]
        heading = None
        for item in finding[group]:
            if item["heading"] != heading:
                heading = item["heading"]
                lines += [f"**{heading}**", ""]
            source = item["source"]
            if item["class"]:
                source += f"; class: {item['class']}"
            if item.get("role"):
                source += f"; the first sentence there on a {item['role']}"
            if item["labels"] > 1:
                source += f"; printed {item['labels']} times in the labels read"
            if item.get("also_names"):
                source += f"; this sentence also names {', '.join(item['also_names'])}"
            if item.get("table"):
                source += "; a table printed as one line, so it does not show which"
                source += f" row or column a word stood in: read {item['table']}"
            lines += [f"> {item['sentence']}", ">", f"> -- {source}", ""]
    for drug, said in finding["own_role"].items():
        if said:
            lines += [f"**The {drug} label on {drug} itself**", ""]
            lines += [f"> {sentence}\n" for sentence in said]
    if finding["left_out"]:
        lines += [
            f"{len(finding['left_out'])} sentences of combination products were left"
            " out: they name another ingredient, or a class that may concern one.",
            "",
        ]
    if finding["shared_class"]:
        lines += [
            f"{len(finding['shared_class'])} more sentences name a class both drugs"
            " belong to, and no use together with another drug.",
            "",
        ]
    if finding["unlisted_roles"]:
        lines += [
            f"{len(finding['unlisted_roles'])} more sentences name an enzyme or"
            " transporter role that RxClass does not give for the other drug.",
            "",
        ]
    lines += ["### Sources asked", ""]
    for source in finding["sources"]:
        detail = f" ({source['detail']})" if source["status"] == "failed" else ""
        lines.append(f"- {source['source']}: {source['status']}{detail}")
    return "\n".join(lines) + "\n"
