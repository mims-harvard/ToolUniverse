"""Ask again with the generic name when a database does not know a brand name.

Many drug databases file a drug under one name only, so 'Plavix' or 'paracetamol'
came back empty from sources that cover clopidogrel and acetaminophen, which reads
as "nothing is known about this drug". RxNorm knows the brand and foreign names.
"""

import functools
import re
import time
from typing import Any, Callable, Dict, List, Tuple

import requests

from .http_utils import request_with_retry

RXNAV = "https://rxnav.nlm.nih.gov/REST"
CHECK_SECONDS = 6.0  # for both questions to RxNorm together
RETRY_AFTER_SECONDS = 60.0  # RxNorm did not answer: do not ask again before
KEEP_SECONDS = 86400.0
MAX_KEPT = 5000

_NOT_FOUND = re.compile(r"\bnot found\b|^No .*\bfound\b", re.I)
_SUFFIX = re.compile(r"-[a-z]{4}$")  # trastuzumab-anns
# MET is a gene first and RxNorm's short form of methionine second.
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{1,5}|[A-Za-z][A-Za-z0-9]{1,3}")
# What may be added to an ingredient without making it another drug: the salts,
# hydrates and esters it is filed without, how it is ground, and that it is the
# human protein. Taken from RxNorm's 3,698 precise names (December 2026). Left out
# on purpose: liposomes, pegylation, isotopes, conjugates, mirror images, resins,
# depot penicillins, and prodrugs sold as a drug of their own (enacarbil).
_SAME_DRUG = frozenset(
    """
    acetate adipate aluminum ammonium anhydrous arginine aspartate axetil benzoate
    besilate besylate bisulfate bitartrate bromide butyrate calcium camsylate
    carbonate chloride choline cilexetil citrate cypionate d-tartrate decahydrate
    decanoate diacetate difumarate dihydrate dihydrochloride dimaleate dimeglumine
    dimesylate diolamine diphosphate dipivoxil dipotassium dipropionate disodium
    disoproxil ditosylate edisylate enanthate epolamine erbumine estolate esylate
    ethanolate ethylsuccinate fumarate furoate gluceptate gluconate glutamate hcl
    hemifumarate hemihydrate hemisulfate heptahydrate hexahydrate hippurate hyclate
    hydrate hydrobromide hydrochloride iodide isethionate kamedoxomil l-malate
    lactate lactobionate laurylsulfate lysine magnesium malate maleate mandelate
    medoxomil meglumine mesylate methylsulfate monohydrate monohydrochloride
    monomesylate monosodium mucate nafate napsylate nitrate octahydrate olamine
    oxalate palmitate pamoate pentahydrate phosphate pidolate pivalate pivoxil
    potassium propanediol propionate proxetil s-malate saccharate salicylate
    sesquihydrate sodium solvate stearate strontium succinate sulfate tartrate
    tetrahydrate tetrasodium tosylate trifenatate trihydrate trisodium tromethamine
    trometamol undecanoate valerate xinafoate zinc
    macrocrystals micronized microsize ultramicrocrystalline
    dna human origin rdna recombinant
    """.split()
)

_known: Dict[str, Tuple[float, List[str]]] = {}
_no_answer_until = 0.0


def _words(name: str) -> set:
    name = _SUFFIX.sub("", name.lower()).replace("dimethyl sulfoxide", "solvate")
    return set(re.findall(r"[^\s,()]+", name))


def _is_same_drug(precise: str, ingredient: str) -> bool:
    """Whether a precise name is the ingredient itself, as a salt or a biosimilar."""
    # The acid of a salt. Fenofibrate is an ester: fenofibric acid is not its acid.
    if (
        ingredient.endswith("ate")
        and precise.lower() == f"{ingredient[:-3]}ic acid".lower()
        and ingredient.lower() != "fenofibrate"
    ):
        return True
    asked, plain = _words(precise), _words(ingredient)
    return plain <= asked and asked - plain <= _SAME_DRUG


def _concepts(reply: Any) -> Dict[str, List[Tuple[str, str]]]:
    """(id, name) by type, from RxNorm's answer to 'what is related to this'."""
    found: Dict[str, List[Tuple[str, str]]] = {"BN": [], "IN": [], "PIN": []}
    for group in reply["relatedGroup"].get("conceptGroup") or []:
        for concept in group.get("conceptProperties") or []:
            found[group["tty"]].append((concept["rxcui"], concept["name"]))
    return found


def _ask_rxnorm(name: str) -> List[str]:
    deadline = time.monotonic() + CHECK_SECONDS
    with requests.Session() as session:

        def get(path: str, **params: Any) -> Any:
            # Connecting and reading may each take half of the time that is left.
            half = max(0.1, (deadline - time.monotonic()) / 2)
            response = request_with_retry(
                session,
                "GET",
                f"{RXNAV}/{path}",
                params=params,
                timeout=(half, half),
                max_attempts=1,
            )
            if response.status_code in range(400, 500) and (
                response.status_code not in (408, 429)
            ):
                return None  # it refuses this name, not every name
            response.raise_for_status()
            return response.json()

        try:
            # search=2: the exact name, else the same name spelled or spaced
            # differently. Several ids are several drugs (TMP): none is taken.
            ids = get("rxcui.json", name=name, search=2)["idGroup"].get("rxnormId")
            if not ids or len(ids) != 1:
                return []
            found = _concepts(get(f"rxcui/{ids[0]}/related.json", tty="IN PIN BN"))
        except (AttributeError, KeyError, TypeError):
            return []  # not the shape RxNorm answers in: it gave no other name

    is_brand = any(rxcui == ids[0] for rxcui, _ in found["BN"])
    if _SYMBOL.fullmatch(name) and not is_brand:
        return []
    ingredients = list(dict.fromkeys(label for _, label in found["IN"]))
    # Several ingredients: the caller leaves a combination alone. And asked for an
    # ingredient itself, RxNorm lists every form made from it.
    if len(ingredients) != 1 or any(rxcui == ids[0] for rxcui, _ in found["IN"]):
        return ingredients
    precise = [label for _, label in found["PIN"]]
    if not precise or any(_is_same_drug(label, ingredients[0]) for label in precise):
        return ingredients
    # 'fam-trastuzumab deruxtecan-nxki': databases leave out the affixes.
    names = [_SUFFIX.sub("", re.sub(r"^(ado|fam)-", "", label)) for label in precise]
    return list(dict.fromkeys(names))


def ingredient_names(name: str) -> List[str]:
    """The active ingredient(s) RxNorm lists for a drug name; [] if it has none.

    RxNorm files some drugs under the one they are made from: Kadcyla (trastuzumab
    emtansine) under trastuzumab, Lutathera (Lu 177) under dotatate, Recorlev
    (levoketoconazole) under ketoconazole. The ingredient is given only when the
    precise name adds nothing but a salt or the like (_SAME_DRUG); otherwise the
    precise name is given, and at worst that one is not found either.

    Raises ``requests.RequestException`` when RxNorm did not answer, and for the
    next minute without asking it.
    """
    global _no_answer_until
    now = time.monotonic()
    kept = _known.get(name)
    if kept and now - kept[0] < KEEP_SECONDS:
        return list(kept[1])
    if now < _no_answer_until:
        raise requests.ConnectionError("RxNorm did not answer a moment ago")
    try:
        names = _ask_rxnorm(name)
    except (requests.RequestException, ValueError) as error:
        _no_answer_until = time.monotonic() + RETRY_AFTER_SECONDS
        raise requests.ConnectionError(f"RxNorm did not answer: {error}") from error
    if len(_known) >= MAX_KEPT:
        _known.clear()
    _known[name] = (now, names)
    return list(names)


def _has_rows(value: Any) -> bool:
    if isinstance(value, list):
        return bool(value)
    return isinstance(value, dict) and any(map(_has_rows, value.values()))


def _name_not_found(result: Any) -> bool:
    return (
        isinstance(result, dict)
        and result.get("status") == "error"
        and bool(_NOT_FOUND.search(str(result.get("error"))))
    )


def _found_nothing(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("status") == "error":
        return _name_not_found(result)
    return "data" in result and not _has_rows(result["data"])


def retry_with_generic_name(run: Callable) -> Callable:
    """Decorate ``run`` of a tool whose config lists ``fields.drug_name_params``.

    Only an answer with nothing in it is asked again, and the second answer says
    which name it is for. A brand of several ingredients is left alone: the drugs
    in it, taken one by one, are not that product.
    """

    @functools.wraps(run)
    def wrapper(self, arguments: Dict[str, Any]) -> Any:
        result = run(self, arguments)
        keys = (self.tool_config.get("fields") or {}).get("drug_name_params") or []
        key = next((k for k in keys if (arguments or {}).get(k)), None)
        if key is None or not _found_nothing(result):
            return result
        given = arguments[key]
        asked = given[0] if isinstance(given, list) and len(given) == 1 else given
        if not isinstance(asked, str):
            return result
        # Past the last page nothing comes back for a name that is listed.
        if arguments.get("offset") and not _found_nothing(
            run(self, {**arguments, "offset": 0})
        ):
            return result
        try:
            names = ingredient_names(asked.strip())
        except requests.RequestException:
            return {
                **result,
                "name_resolution": {
                    "asked_for": asked,
                    "searched_for": asked,
                    "note": (
                        f"This search found nothing for '{asked}'. Whether that is a "
                        "brand or foreign name of a drug listed here under another "
                        "name could not be checked, because RxNorm did not answer. "
                        "Try the generic name."
                    ),
                },
            }
        if len(names) != 1 or names[0].lower() == asked.strip().lower():
            return result
        generic = names[0]
        again = run(
            self,
            {**arguments, key: [generic] if isinstance(given, list) else generic},
        )
        # An empty second answer still counts when the first said "not found":
        # CPIC knows warfarin (Coumadin) and says why it has no table. A second
        # request that failed must not leave "nothing" standing as the answer.
        if _name_not_found(again) or (
            _found_nothing(again) and not _name_not_found(result)
        ):
            return result
        return {
            **again,
            "name_resolution": {
                "asked_for": asked,
                "searched_for": generic,
                "note": (
                    f"This search found nothing for '{asked}'. RxNorm gives the drug "
                    f"in it as {generic}, so this answer is for {generic}."
                ),
            },
        }

    return wrapper
