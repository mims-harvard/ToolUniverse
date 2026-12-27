"""Ask again with the generic name when a database does not know a brand name.

Many drug databases file a drug under one name only, so 'Plavix' or 'paracetamol'
came back empty from sources that cover clopidogrel and acetaminophen, which reads
as "nothing is known about this drug". RxNorm knows the brand and foreign names.
"""

import functools
import re
from typing import Any, Callable, Dict, List

import requests

from .http_utils import request_with_retry

RXNAV = "https://rxnav.nlm.nih.gov/REST"
_NOT_FOUND = re.compile(r"\bnot found\b|^No .*\bfound\b", re.I)
# RxNorm files some conjugates and isotopes under the part they are built on:
# Kadcyla (trastuzumab emtansine) under trastuzumab, Lutathera (Lu 177) under
# dotatate. Those are other drugs, so for them the precise name is searched.
_ANOTHER_DRUG = re.compile(r"mab [a-z]|\b[A-Z][a-z]?[ -]?\d{2,3}\b|-\d{2,3}-")


def ingredient_names(name: str) -> List[str]:
    """The active ingredient(s) RxNorm lists for a drug name; [] if it has none.

    A conjugate or an isotope is given by its own name, not its carrier's.
    """
    with requests.Session() as session:

        def get(path: str, **params: Any) -> Dict[str, Any]:
            response = request_with_retry(
                session,
                "GET",
                f"{RXNAV}/{path}",
                params=params,
                timeout=10,
                max_attempts=2,
            )
            response.raise_for_status()
            return response.json()

        # search=2: the exact name, else the same name spelled or spaced differently.
        found = get("rxcui.json", name=name, search=2).get("idGroup") or {}
        ids = found.get("rxnormId") or []
        if not ids:
            return []
        related = get(f"rxcui/{ids[0]}/related.json", tty="IN PIN")
    concepts: Dict[str, List[Dict[str, Any]]] = {"IN": [], "PIN": []}
    for group in (related.get("relatedGroup") or {}).get("conceptGroup") or []:
        concepts.setdefault(group.get("tty"), []).extend(
            group.get("conceptProperties") or []
        )
    # Asked for an ingredient itself, RxNorm lists every form made from it.
    if ids[0] not in [concept["rxcui"] for concept in concepts["IN"]]:
        precise = [
            c["name"] for c in concepts["PIN"] if _ANOTHER_DRUG.search(c["name"])
        ]
        if precise:
            # 'fam-trastuzumab deruxtecan-nxki': databases leave out the affixes.
            names = [re.sub(r"^(ado|fam)-|-[a-z]{4}$", "", name) for name in precise]
            return list(dict.fromkeys(names))
    return list(dict.fromkeys(concept["name"] for concept in concepts["IN"]))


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
        except (requests.RequestException, ValueError):
            return result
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
                    f"This search found nothing for '{asked}'. RxNorm gives its active "
                    f"ingredient as {generic}, so this answer is for {generic}."
                ),
            },
        }

    return wrapper
