"""One species table for every tool that takes a species, organism or taxon.

Services want one spelling each: 'Homo sapiens', 9606, 'homo_sapiens',
'hsapiens', 'hsa', ... Decorate a tool's ``run`` and a caller may give the
common name, the scientific name or the NCBI taxon id::

    @species_params(organism=TAXID)
    def run(self, arguments): ...

Tools of type ``SpeciesRESTTool`` (species_rest_tool.py) declare the same thing in their config:
``"fields": {"species_params": {"organism": "taxid"}}``.
"""

import copy
import functools
import re
from typing import Any, Callable, Dict, NamedTuple, Optional, Tuple


class Species(NamedTuple):
    taxid: str
    scientific: str
    common: str
    kegg: str
    uniprot: str
    aliases: Tuple[str, ...] = ()


# Only names that mean one species. 'monkey', 'frog', 'fish' and 'nematode' do not.
SPECIES = (
    Species("9606", "Homo sapiens", "human", "hsa", "HUMAN"),
    Species("10090", "Mus musculus", "mouse", "mmu", "MOUSE", ("house mouse",)),
    Species(
        "10116", "Rattus norvegicus", "rat", "rno", "RAT", ("brown rat", "norway rat")
    ),
    Species("7955", "Danio rerio", "zebrafish", "dre", "DANRE", ("zebra fish",)),
    Species(
        "7227",
        "Drosophila melanogaster",
        "fruit fly",
        "dme",
        "DROME",
        ("fly", "fruitfly"),
    ),
    Species(
        "6239",
        "Caenorhabditis elegans",
        "worm",
        "cel",
        "CAEEL",
    ),
    Species(
        "4932",
        "Saccharomyces cerevisiae",
        "yeast",
        "sce",
        "YEAST",
        ("budding yeast", "baker's yeast", "bakers yeast"),
    ),
    Species(
        "4896", "Schizosaccharomyces pombe", "fission yeast", "spo", "SCHPO", ("pombe",)
    ),
    Species("562", "Escherichia coli", "E. coli", "eco", "ECOLI", ("ecoli",)),
    Species(
        "3702", "Arabidopsis thaliana", "arabidopsis", "ath", "ARATH", ("thale cress",)
    ),
    Species("9031", "Gallus gallus", "chicken", "gga", "CHICK"),
    Species("9823", "Sus scrofa", "pig", "ssc", "PIG"),
    Species("9913", "Bos taurus", "cow", "bta", "BOVIN", ("cattle", "bovine")),
    Species(
        "9615", "Canis lupus familiaris", "dog", "cfa", "CANLF", ("canis familiaris",)
    ),
    Species("9685", "Felis catus", "cat", "fca", "FELCA"),
    Species("9986", "Oryctolagus cuniculus", "rabbit", "ocu", "RABIT"),
    Species("9940", "Ovis aries", "sheep", "oas", "SHEEP"),
    Species("9925", "Capra hircus", "goat", "chx", "CAPHI"),
    Species("9796", "Equus caballus", "horse", "ecb", "HORSE"),
    Species(
        "9544",
        "Macaca mulatta",
        "rhesus macaque",
        "mcc",
        "MACMU",
        ("rhesus", "rhesus monkey"),
    ),
    Species("9598", "Pan troglodytes", "chimpanzee", "ptr", "PANTR", ("chimp",)),
    Species("10141", "Cavia porcellus", "guinea pig", "cpoc", "CAVPO"),
    Species("8364", "Xenopus tropicalis", "western clawed frog", "xtr", "XENTR"),
    Species("4577", "Zea mays", "maize", "zma", "MAIZE", ("corn",)),
    Species("4530", "Oryza sativa", "rice", "osa", "ORYSA"),
    Species("8355", "Xenopus laevis", "African clawed frog", "xla", "XENLA"),
)

# Strain ids under which many databases file the species' one reference genome.
_STRAIN_OF = {
    "559292": "4932",
    "284812": "4896",
    "83333": "562",
    "511145": "562",
}


def with_strains(taxid: Any) -> Tuple[str, ...]:
    """The taxon id and its reference strains', for a database that files by strain."""
    return (str(taxid), *(s for s, of in _STRAIN_OF.items() if of == str(taxid)))


ACCEPTED = (
    "Accepted: the common name ('human') or scientific name ('Homo sapiens') of a "
    "usual species, or an NCBI taxon id (9606)."
)


def _key(value: Any) -> str:
    text = re.sub(r"[\s_]+", " ", str(value).strip().lower())
    return re.sub(r"^(ncbitaxon|taxon|taxid|tax id|txid|ox)\s*:?\s*(?=\d+$)", "", text)


def _short(scientific: str) -> str:
    """'hsapiens', 'clfamiliaris'."""
    *first, last = scientific.lower().split()
    return "".join(word[0] for word in first) + last


def _index() -> Dict[str, Species]:
    index: Dict[str, Species] = {}
    for one in SPECIES:
        genus, epithet = one.scientific.lower().split(" ", 1)
        for name in (
            one.taxid,
            one.scientific,
            one.common,
            *one.aliases,
            one.scientific.replace(" ", ""),
            f"{genus[0]}. {epithet}",
            f"{genus[0]}.{epithet}",
            f"{genus[0]} {epithet}",
            _short(one.scientific),
        ):
            index[_key(name)] = one
    return index


_INDEX = _index()


def find_species(value: Any) -> Optional[Species]:
    """The species a caller means, or None when the table does not hold it."""
    if value is None or isinstance(value, bool):
        return None
    return _INDEX.get(_key(value))


class Form:
    """How one service spells a species.

    write   spells a species of the table (None: the service does not have it)
    accept  spells any other value. A word goes on to the service, which may know
            it; None refuses it, for a service that takes a number or a fixed list
    needs   ends the error text: what to give for a species outside the table
    """

    def __init__(
        self,
        write: Callable[[Species], Any],
        accept: Callable[[str], Any],
        needs: str,
    ):
        self.write, self.accept, self.needs = write, accept, needs

    def __call__(self, **spelt: Any) -> "Form":
        """This form with single species spelt differently: TAXID(yeast="559292")."""
        special = {_INDEX[_key(k)].taxid: v for k, v in spelt.items()}
        form = copy.copy(self)
        form.write = lambda s: special[s.taxid] if s.taxid in special else self.write(s)
        return form

    def known(self, value: Any) -> bool:
        """False: the value is sent without knowing that it names a species."""
        return bool(
            find_species(value)
            or _key(value) in _STRAIN_OF
            or str(value) in {str(self.write(s)) for s in SPECIES}
        )

    def convert(self, value: Any, name: str = "species") -> Tuple[Any, Optional[str]]:
        """(value in this form, None), or (value, error text)."""
        if value is None or isinstance(value, bool) or not str(value).strip():
            return value, None
        species = find_species(value)
        spelt = self.write(species) if species else self.accept(str(value).strip())
        if spelt in (None, _key(value)) and _key(value) in _STRAIN_OF:
            # A strain's id says nothing to a service that takes names.
            by_name = self.write(_INDEX[_STRAIN_OF[_key(value)]])
            spelt = spelt if re.search(r"\d", str(by_name)) else by_name
        if spelt is not None:
            return spelt, None
        return value, (
            f"{name}={value!r} is not a species this tool knows by name. {ACCEPTED} "
            f"{self.needs}"
        )


class KeepsCommonNames(Form):
    """For a source that knows common names itself, where 'mouse' finds more than
    'Mus musculus'. Ids and scientific names are written as usual, and so are the
    common names in ``unknown``, which the source does not know."""

    def __init__(self, write, accept, needs, unknown: Tuple[str, ...] = ()):
        super().__init__(write, accept, needs)
        self.unknown = {_key(word) for word in unknown}

    def convert(self, value: Any, name: str = "species") -> Tuple[Any, Optional[str]]:
        species, key = find_species(value), _key(value)
        if species and key not in self.unknown:
            if key in map(_key, (species.common, *species.aliases)):
                return str(value).strip(), None
        return super().convert(value, name)


class EachOf(Form):
    """A form for every item of a comma-separated list."""

    def __init__(self, one: Form):
        super().__init__(one.write, one.accept, one.needs)

    def known(self, value: Any) -> bool:
        return all(super(EachOf, self).known(part) for part in str(value).split(","))

    def convert(self, value: Any, name: str = "species") -> Tuple[Any, Optional[str]]:
        spelt = []
        for part in [] if value is None else str(value).split(","):
            new, error = super().convert(part.strip(), name)
            if error:
                return value, error
            spelt.append(str(new))
        return (",".join(spelt) if spelt else value), None


class OneOf(Form):
    """A service that has a fixed list: OneOf({"human": "HomoSapiens"}, "all").

    The values after the dictionary are no species but are allowed too.
    """

    def __init__(self, values: Dict[str, Any], *also: str):
        by_taxid = {_INDEX[_key(k)].taxid: v for k, v in values.items()}
        own = {str(v).lower(): v for v in (*values.values(), *also)}
        listed = ", ".join(repr(k) for k in (*values, *also))
        super().__init__(
            lambda s: by_taxid.get(s.taxid),
            lambda text: own.get(text.lower()),
            f"It covers only: {listed}.",
        )

    def known(self, value: Any) -> bool:
        return True


def _number(text: str) -> Optional[str]:
    text = _key(text)
    return text if text.isdigit() else None


def _word(text: str) -> Optional[str]:
    """Any word. A number is a taxon id, which a service of names cannot look up."""
    return None if text.isdigit() else text


def _slug(text: str) -> str:
    return re.sub(r"[\s_]+", "_", text.lower())


_KNOWN = "Common names known here: " + ", ".join(s.common for s in SPECIES) + "."
_NEEDS_ID = (
    "For other species give the taxon id, which EBITaxonomy_get_by_scientific_name "
    f"finds. {_KNOWN}"
)
_NEEDS_NAME = f"For other species give the scientific name. {_KNOWN}"

TAXID = Form(lambda s: s.taxid, _number, _NEEDS_ID)
# For services that also look a name up.
TAXID_OR_NAME = Form(lambda s: s.taxid, lambda t: _number(t) or t, _NEEDS_ID)
TAXID_INT = Form(
    lambda s: int(s.taxid),
    lambda t: int(_number(t)) if _number(t) else None,
    _NEEDS_ID,
)
TAXON_CURIE = Form(
    lambda s: f"NCBITaxon:{s.taxid}",
    lambda t: f"NCBITaxon:{_number(t)}" if _number(t) else t,
    _NEEDS_ID,
)
SCIENTIFIC = Form(lambda s: s.scientific, _word, _NEEDS_NAME)
COMMON_OR_SCIENTIFIC = KeepsCommonNames(lambda s: s.scientific, _word, _NEEDS_NAME)
COMMON = Form(lambda s: s.common, _word, _NEEDS_NAME)
SLUG = Form(lambda s: s.scientific.lower().replace(" ", "_"), _slug, _NEEDS_NAME)
SHORT = Form(
    lambda s: _short(s.scientific),
    lambda t: _short(t) if " " in t else t,
    _NEEDS_NAME,
)


def _initial(name: "re.Match[str]") -> str:
    return f"{name[1].lower()}_{name[2]}"


INITIAL = Form(  # h_sapiens
    lambda s: s.scientific[0].lower() + "_" + s.scientific.lower().split()[-1],
    lambda t: re.sub(r"^([A-Z])[a-z]+ ([a-z]+)$", _initial, t),
    _NEEDS_NAME,
)
# NCBI's [Organism] field takes txid<id>, a name of any rank and most common names:
# 'mouse' is there the genus Mus and Mus musculus, 'cattle' the genus Bos.
ENTREZ = KeepsCommonNames(
    lambda s: s.scientific,
    lambda t: f"txid{_number(t)}" if _number(t) else t,
    _NEEDS_NAME,
    unknown=(
        *("fly", "fruitfly", "worm", "yeast", "budding yeast", "bakers yeast"),
        *("pombe", "ecoli", "rhesus", "chimp", "corn"),
    ),
)
KEGG = Form(
    lambda s: s.kegg,
    # 'ko' and 'map' are KEGG's reference pathways.
    lambda t: t.lower() if re.fullmatch(r"[A-Za-z]{2,4}|[Tt]\d{5}", t) else t,
    f"For other species give the KEGG organism code (hsa is human). {_KNOWN}",
)
UNIPROT_CODE = Form(
    lambda s: s.uniprot,
    lambda t: t.upper() if re.fullmatch(r"[A-Za-z0-9]{3,5}|\d+", t) else t,
    f"For other species give the taxon id or the UniProt code (HUMAN). {_KNOWN}",
)

# The names that ``fields.species_params`` of a SpeciesRESTTool config uses.
FORMS = {
    "taxid_int": TAXID_INT,
    "common": COMMON,
    "slug": SLUG,
}


_ENVELOPE = {"status", "success", "metadata", "note", "query", "endpoint", "url"}
_TOTAL = re.compile(r"total|totalHits|count|total_\w+|\w+_count")


def _has_no_records(result: Dict[str, Any]) -> bool:
    """True when a success holds no record.

    The records are in ``data`` or beside ``status``, as a list or as a dictionary
    with its totals. A dictionary without a total is itself one record, however many
    of its lists are empty.
    """
    data = result.get("data", {k: v for k, v in result.items() if k not in _ENVELOPE})
    if not isinstance(data, dict):
        return not data
    totals = [
        str(value)
        for part in (data, *(v for v in data.values() if isinstance(v, dict)))
        for key, value in part.items()
        if _TOTAL.fullmatch(key) and str(value).isdigit()
    ]
    return not data or (bool(totals) and not any(map(int, totals)))


def run_with_species(
    run: Callable[[Any], Any], arguments: Any, forms: Dict[str, Form]
) -> Any:
    """Call ``run`` with each species in the service's form, or return the error.

    A name outside the table goes to the service as given. When no record comes
    back, ``species_note`` names the accepted forms.
    """
    if not isinstance(arguments, dict):
        return run(arguments)
    changed, notes = {}, []
    for name, form in forms.items():
        value = arguments.get(name)
        if not isinstance(value, (str, int, float)):  # the tool checks its types
            continue
        changed[name], error = form.convert(value, name)
        if error:
            return {"status": "error", "error": error, "parameter": name}
        if str(value).strip() and not form.known(value):
            notes.append(
                f"{name}={value!r} is outside ToolUniverse's own species table and was "
                "sent as given, so check it before reading this as 'no data'. "
                f"{ACCEPTED} {form.needs}"
            )
    result = run({**arguments, **changed} if changed else arguments)
    if not notes or not isinstance(result, dict):
        return result
    if result.get("status") == "error":
        return {"species_note": " ".join(notes), **result}
    if result.get("status") != "success" or not _has_no_records(result):
        return result
    note = " ".join(["No records came back.", *notes])
    if isinstance(result.get("metadata"), dict):
        return {**result, "metadata": {"species_note": note, **result["metadata"]}}
    return {"species_note": note, **result}


def species_params(**forms: Form):
    """Decorate a tool's ``run``: the named parameters take a species in any form."""

    def decorate(run):
        @functools.wraps(run)
        def wrapper(self, arguments=None, *args, **kwargs):
            return run_with_species(
                lambda given: run(self, given, *args, **kwargs), arguments, forms
            )

        wrapper.species_forms = forms
        return wrapper

    return decorate
