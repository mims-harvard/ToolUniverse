"""
Query analysis shared by the clinical lookup tools (PMC_search_fulltext,
StatPearls_search, Reference_find_statements).

An agent's lookup query is usually a few words naming one or more medicines,
a patient group or condition, and what it wants to know ("vancomycin preterm
neonate dosing interval"). ``parse_clinical_query`` splits such a query into

  * medicines: recognised from a local name list, each with the names to
    search (a brand name also brings its generic name);
  * topic words: the patient group, the condition and other content words;
  * aspect words: what is asked about the topic (dose, interval, monitoring,
    interaction ...), which rank passages but are not required in them.

``clinical_terms`` maps text to canonical word stems used for ranking
("dosing" = "dose", "kidney" = "renal", "newborn" = "neonat").

Medicine names come from two optional local sources; without either, no
medicine is recognised and every word is treated as a topic word:

  * the LactMed and LiverTox indexes built by
    ``python -m tooluniverse.ncbi_bookshelf_index build --books lactmed livertox``
    (read from ``$TOOLUNIVERSE_BOOKSHELF_DIR`` or the default cache directory);
  * a brand-to-generic name list, a JSON object
    ``{"lower-case name": "lower-case generic name", ...}`` whose path is in
    ``$TOOLUNIVERSE_DRUG_NAME_INDEX`` (for example built from the openFDA
    label ``openfda.brand_name`` / ``openfda.generic_name`` fields).

No drug, disease or article is named in this module; the word lists are
general clinical vocabulary.
"""

import functools
import json
import os
import re
import sqlite3

DRUG_NAME_INDEX_ENV = "TOOLUNIVERSE_DRUG_NAME_INDEX"

# Function words and generic words that carry no topic of their own.
STOP_WORDS = frozenset(
    "a an and or of the to in on for with by at as is are be was were from that "
    "this these those it its patients patient use used using drug drugs what "
    "which when how does do can about information vs versus e g eg i ie etc into "
    "than then there their such any all also other both each per if after before "
    "within without during between among whose who whom".split()
)
# Request words: they say what kind of answer is wanted, not what it is about.
REQUEST_WORDS = frozenset(
    "guidance guideline guidelines recommendation recommendations recommended "
    "recommend evidence review reviews literature current find determine check "
    "assess compare verify identify establish confirm evaluate including include "
    "specifically especially whether regarding role roles option options approach "
    "approaches management manage consideration considerations data study studies "
    "clinical practice relevant appropriate typical common commonly key risk risks "
    "safety safe dose doses dosing dosage benefit benefits severe mild moderate "
    "contraindication contraindications contraindicated adverse effect effects "
    "efficacy indication indications treatment treatments therapy therapies "
    "therapeutic monitoring adjustment adjustments adjust level levels limit limits "
    "maximum range outcome outcomes comparative comparison preferred available "
    "availability use usage need needed required requirement selection select "
    "choice choose evidencebased based".split()
)
# Words of an agent's query that carry no topic.
QUERY_FILLER_WORDS = frozenset(
    "very suspected suspect possible potential potentially specific specifically "
    "patient patients group groups including include includes typical typically "
    "usual usually common commonly current currently known new newly related "
    "associated based like given giving receiving taking take taken need needs "
    "needed should would could may might must recommended appropriate adult adults "
    "case cases versus vs".split()
)
# Units and frequency words: never searched (numbers are not either), but a
# passage holding a dose still ranks higher for a dosing question.
UNIT_WORDS = frozenset(
    "mg mcg ug g kg ml l dl h hr hrs hour hours hourly day days daily week weeks "
    "wk wks w d min mins minute minutes every q qd bid tid qid q6h q8h q12h q24h "
    "q36h q48h iu unit units times twice once per mmol meq mm mmhg year years yr "
    "yrs old month months mo".split()
)
# Aspect words: what is asked about the topic; they rank passages, they are
# not required in them.
ASPECT_WORDS = frozenset(
    "dose doses dosing dosage dosages dosed interval intervals regimen regimens "
    "schedule schedules frequency adjustment adjustments adjust adjusted adjusting "
    "loading maintenance extended extendedinterval extended-interval monitoring "
    "monitor level levels trough troughs peak peaks concentration concentrations "
    "interaction interactions safety risk risks adverse effect effects "
    "contraindication contraindications contraindicated warning warnings "
    "precaution precautions treatment treatments therapy therapies management "
    "manage recommendation recommendations recommended guideline guidelines "
    "evidence first-line firstline alternative alternatives choice options option "
    "empiric empirical prophylaxis duration table tables pharmacokinetics "
    "pharmacokinetic pk clearance indication indications use usage avoid initial "
    "starting start maximum max limit limits reduction reduce reduced "
    "administration route mechanism action toxicity overdose efficacy outcome "
    "outcomes comparison compared versus vs preferred considerations consideration "
    "information data review".split()
)
DOSE_ASPECT_WORDS = frozenset(
    "dose doses dosing dosage dosages dosed interval intervals regimen regimens "
    "schedule frequency adjustment adjustments loading maintenance extended "
    "extendedinterval extended-interval maximum max initial starting "
    "reduction".split()
)
# A dose, a dosing interval or a daily frequency written in a passage.
DOSE_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:-|–|to)?\s*\d*(?:[.,]\d+)?\s*(?:mg|mcg|µg|μg|g|units?|iu|mmol|meq)"
    r"(?:\s*/\s*(?:kg|m2|m²|day|dose|d|h))?\b|\bq\s?\d+\s?h\b|\bevery\s+\d+(?:\s*(?:-|–|to)\s*\d+)?"
    r"\s*(?:h|hr|hrs|hours?|days?)\b|\b(?:once|twice|three times)\s+(?:a\s+)?daily\b",
    re.I,
)
# Drug-class words ("antibiotic"): once the medicines themselves are named
# they say nothing more about the topic.
CLASS_WORDS = frozenset(
    "antibiotic antibiotics antimicrobial antimicrobials antibacterial "
    "antibacterials medication medications medicine medicines drug drugs agent "
    "agents analgesic analgesics anticoagulant anticoagulants antifungal "
    "antifungals antiviral antivirals regimen regimens".split()
)
# Salt and dosage-form words that follow a medicine name ("tramadol
# hydrochloride"); not searched.
SALT_FORM_WORDS = frozenset(
    "hydrochloride hcl sodium potassium calcium magnesium sulfate sulphate citrate "
    "acetate phosphate maleate tartrate succinate mesylate besylate fumarate "
    "bromide chloride hyclate monohydrate dihydrate trihydrate er xr sr ir "
    "extended-release immediate-release injection tablets tablet capsules capsule "
    "oral solution suspension".split()
)
# Names in the local name lists that are not medicines in a query's sense
# (dosage forms, nutrients, everyday words).
_NOT_MEDICINE_NAMES = frozenset(
    "spray patch gum lozenge drops cream ointment gel solution tablet lipase "
    "women cool water oxygen iron sodium calcium potassium magnesium zinc alcohol "
    "caffeine glucose vitamin milk food diet salt protein fat sugar air light heat "
    "cold blood plasma serum dose acid base".split()
)
# Patient-population stems: when a query names one, a passage (or its
# article / chapter) must be about it.
POPULATION_STEMS = frozenset(
    "neonat preterm pediatr elder pregnan lactat breastf adolescen".split()
)
# Words in a passage that show it is about the patient group (age-based
# neonatal dosing is written with GA / PMA / PNA).
_NEONATAL_SIGNS = frozenset(
    "neonat preterm postmenstru postnat gestat pma pna ga birthweight nicu vlbw "
    "elbw".split()
)
_POPULATION_SIGNS = {
    "neonat": _NEONATAL_SIGNS,
    "preterm": _NEONATAL_SIGNS,
    "pediatr": frozenset({"pediatr", "neonat", "adolescen"}),
    "elder": frozenset({"elder", "geriatr"}),
    "pregnan": frozenset({"pregnan", "trimest", "gestat", "obstetr"}),
}
# Scoring equivalents: a word starting with any prefix of a group counts as
# the group's first prefix (general clinical vocabulary).
_CANONICAL_GROUPS = (
    ("neonat", "newborn", "infant"),
    ("renal", "kidney", "ckd", "nephr"),
    ("hepat", "liver"),
    ("pregnan",),
    ("elder", "older", "geriatr"),
    ("pediatr", "paediatr", "child"),
    ("cardiac", "heart"),
    ("dose", "regimen"),
)
_CANONICAL_PREFIX = {
    prefix: group[0] for group in _CANONICAL_GROUPS for prefix in group
}
_DOSE_FORMS = frozenset("dose doses dosing dosage dosages dosed".split())
_TERM_STOP_WORDS = STOP_WORDS | frozenset(
    "not no may can will would should has have had been being were".split()
)
_DASHES = ("‐", "‑", "‒", "–", "—")
_NAME = re.compile(r"^[a-z0-9][a-z0-9 \-]*$")


def normalize_query_text(text):
    """Lower case, with every dash character written as '-'."""
    text = str(text).lower()
    for dash in _DASHES:
        text = text.replace(dash, "-")
    return text


def clinical_stem(word):
    """Canonical stem of one word: equivalent clinical words share a stem
    ("kidney" -> "renal", "dosing" -> "dose"), otherwise a light suffix strip."""
    word = word.lower().replace("-", "")
    for prefix, canonical in _CANONICAL_PREFIX.items():
        if word.startswith(prefix) and (len(prefix) >= 4 or word == prefix):
            return canonical
    if word in _DOSE_FORMS:
        return "dose"
    if word.endswith("ies") and len(word) >= 6:
        word = word[:-3] + "y"
    elif (
        word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) >= 5
    ):
        word = word[:-1]
    for suffix, replacement in (
        ("ation", "ate"),
        ("ment", ""),
        ("ity", ""),
        ("ically", ""),
        ("ical", ""),
        ("ing", ""),
        ("ied", "y"),
        ("ed", ""),
        ("al", ""),
        ("e", ""),
    ):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)] + replacement
    return word


def clinical_terms(text):
    """Canonical stems of a text's words (stopwords and numbers left out)."""
    return [
        clinical_stem(word)
        for word in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalize_query_text(text))
        if word not in _TERM_STOP_WORDS and len(word) > 1 and not word[0].isdigit()
    ]


def has_population_sign(population_stems, text):
    """True when ``text`` has a word showing it is about one of the patient
    groups (POPULATION_STEMS) in ``population_stems``."""
    signs = set().union(*[_POPULATION_SIGNS.get(t, {t}) for t in population_stems])
    for word in re.findall(r"[a-z]+", str(text).lower()):
        for sign in signs:
            if (word == sign) if len(sign) <= 4 else word.startswith(sign):
                return True
    return False


def drug_lexicon():
    """``{lower-case medicine name: generic name}`` from the local name lists
    (see the module docstring); empty when neither is installed."""
    from .ncbi_bookshelf_index import default_index_dir

    return _load_drug_lexicon(
        default_index_dir(), os.environ.get(DRUG_NAME_INDEX_ENV, "").strip()
    )


@functools.lru_cache(maxsize=4)
def _load_drug_lexicon(bookshelf_dir, name_index_path):
    lexicon = {}
    for file_name in ("lactmed.sqlite", "livertox.sqlite"):
        path = os.path.join(os.path.expanduser(bookshelf_dir), file_name)
        if not os.path.isfile(path):
            continue
        try:
            conn = sqlite3.connect(
                "file:%s?mode=ro&immutable=1" % os.path.realpath(path), uri=True
            )
            try:
                rows = conn.execute(
                    "SELECT n.name_norm, n.kind, r.title FROM names n"
                    " JOIN records r USING (record_id) WHERE r.record_type = 'drug'"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:  # the name list is optional
            continue
        for name, kind, title in rows:
            if kind == "record_id":
                continue
            name = str(name or "").strip().lower()
            title = str(title or "").strip().lower()
            if (
                len(name) < 4
                or name in _NOT_MEDICINE_NAMES
                or not _NAME.match(name)
                or len(name.split()) > 3
                or re.search(r"\b(agents?|drugs?|products?)\b", title)
            ):
                continue
            lexicon.setdefault(name, title if _NAME.match(title) else name)
    if name_index_path and os.path.isfile(name_index_path):
        try:
            with open(name_index_path, encoding="utf-8") as handle:
                names = json.load(handle)
            items = list(names.items())
        except (OSError, ValueError, AttributeError):
            items = []
        for name, generic in items:
            name = str(name).strip().lower()
            # biologic suffix ("-xxxx") of a nonproprietary name
            generic = re.sub(r"-[a-z]{4}$", "", str(generic).strip().lower())
            if (
                len(name) < 4
                or name in _NOT_MEDICINE_NAMES
                or len(name.split()) > 3
                or not _NAME.match(name)
                or not _NAME.match(generic)
            ):
                continue
            lexicon.setdefault(name, generic)
            if len(generic) >= 4 and generic not in _NOT_MEDICINE_NAMES:
                lexicon.setdefault(generic, generic)
    return lexicon


def parse_clinical_query(query):
    """``(medicines, topic_words, aspect_words)`` of a query.

    A medicine is ``(name as written, [names to search])``, the generic name
    added for a brand name; a name of up to three words is recognised, and
    salt or form words after it are dropped. Topic and aspect words keep
    their query order. Numbers and units are left out of both."""
    tokens = re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", normalize_query_text(query))
    lexicon = drug_lexicon()
    medicines, used = [], set()
    i = 0
    while i < len(tokens):
        found = None
        for n in (3, 2, 1):
            candidate = " ".join(tokens[i : i + n])
            if len(tokens[i : i + n]) == n and candidate in lexicon:
                found = (candidate, n)
                break
        if not found:
            i += 1
            continue
        name, n = found
        generic = lexicon[name]
        names = [name] + ([generic] if generic != name else [])
        if not any(generic == m[1][-1] or name in m[1] for m in medicines):
            medicines.append((name, names))
        used.update(range(i, i + n))
        i += n
        while i < len(tokens) and tokens[i] in SALT_FORM_WORDS:
            used.add(i)
            i += 1
    topic, aspect = [], []
    for j, token in enumerate(tokens):
        if j in used:
            continue
        for part in token.split("/"):
            joined = part.replace("-", "")
            if (
                re.match(r"^\d", part)
                or part in UNIT_WORDS
                or len(part) < 2
                or part in STOP_WORDS
                or part in QUERY_FILLER_WORDS
            ):
                continue
            if (
                part in ASPECT_WORDS
                or joined in ASPECT_WORDS
                or part in REQUEST_WORDS
                or joined in REQUEST_WORDS
            ):
                if part not in aspect:
                    aspect.append(part)
            elif part not in topic:
                topic.append(part)
    if medicines:
        classes = [w for w in topic if w.replace("-", "") in CLASS_WORDS]
        topic = [w for w in topic if w not in classes]
        aspect = aspect + [w for w in classes if w not in aspect]
    return medicines, topic, aspect
