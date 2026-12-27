"""Molecular-formula parsing and standard atomic weights.

Shared by the calculators that read a formula string. It exists because two of
them parsed with a bare ``re.findall`` over element/number pairs, which ignores
parentheses (``Ca(OH)2`` became Ca O H2 instead of Ca O2 H2) and silently gave
an unknown element a mass of zero (``NaCl`` weighed 35.45 g/mol, with sodium
reported as 0.00% of the mass).

Standard atomic weights are the IUPAC 2021 conventional values; elements with
no stable isotope carry the mass number of their longest-lived isotope.
"""

import re
from typing import Dict, List, Tuple

ATOMIC_WEIGHTS: Dict[str, float] = {
    "H": 1.008, "He": 4.0026, "Li": 6.94, "Be": 9.0122, "B": 10.81,
    "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Ne": 20.180,
    "Na": 22.990, "Mg": 24.305, "Al": 26.982, "Si": 28.085, "P": 30.974,
    "S": 32.06, "Cl": 35.45, "Ar": 39.95, "K": 39.098, "Ca": 40.078,
    "Sc": 44.956, "Ti": 47.867, "V": 50.942, "Cr": 51.996, "Mn": 54.938,
    "Fe": 55.845, "Co": 58.933, "Ni": 58.693, "Cu": 63.546, "Zn": 65.38,
    "Ga": 69.723, "Ge": 72.630, "As": 74.922, "Se": 78.971, "Br": 79.904,
    "Kr": 83.798, "Rb": 85.468, "Sr": 87.62, "Y": 88.906, "Zr": 91.224,
    "Nb": 92.906, "Mo": 95.95, "Tc": 98.0, "Ru": 101.07, "Rh": 102.91,
    "Pd": 106.42, "Ag": 107.87, "Cd": 112.41, "In": 114.82, "Sn": 118.71,
    "Sb": 121.76, "Te": 127.60, "I": 126.90, "Xe": 131.29, "Cs": 132.91,
    "Ba": 137.33, "La": 138.91, "Ce": 140.12, "Pr": 140.91, "Nd": 144.24,
    "Pm": 145.0, "Sm": 150.36, "Eu": 151.96, "Gd": 157.25, "Tb": 158.93,
    "Dy": 162.50, "Ho": 164.93, "Er": 167.26, "Tm": 168.93, "Yb": 173.05,
    "Lu": 174.97, "Hf": 178.49, "Ta": 180.95, "W": 183.84, "Re": 186.21,
    "Os": 190.23, "Ir": 192.22, "Pt": 195.08, "Au": 196.97, "Hg": 200.59,
    "Tl": 204.38, "Pb": 207.2, "Bi": 208.98, "Po": 209.0, "At": 210.0,
    "Rn": 222.0, "Fr": 223.0, "Ra": 226.0, "Ac": 227.0, "Th": 232.04,
    "Pa": 231.04, "U": 238.03, "Np": 237.0, "Pu": 244.0, "Am": 243.0,
    "Cm": 247.0, "Bk": 247.0, "Cf": 251.0, "Es": 252.0, "Fm": 257.0,
    "Md": 258.0, "No": 259.0, "Lr": 266.0, "Rf": 267.0, "Db": 268.0,
    "Sg": 269.0, "Bh": 270.0, "Hs": 269.0, "Mt": 278.0, "Ds": 281.0,
    "Rg": 282.0, "Cn": 285.0, "Nh": 286.0, "Fl": 289.0, "Mc": 290.0,
    "Lv": 293.0, "Ts": 294.0, "Og": 294.0,
    # Hydrogen isotopes, written as elements in hydration and labelling.
    "D": 2.0141, "T": 3.0160,
}

_ELEMENT = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)")
_COUNT = re.compile(r"\d+\.?\d*")
# A hydrate dot: CuSO4.5H2O, CuSO4*5H2O, CuSO4·5H2O.
_HYDRATE = re.compile(r"[.*\u00b7\u22c5]")


class FormulaError(ValueError):
    """A formula string that cannot be read as a composition."""


def parse_formula(formula: str) -> Dict[str, float]:
    """Element counts for a formula, honouring parentheses and hydrate dots.

    Counts are floats so that a hydrate multiplier or a fractional subscript
    survives; whole numbers come back as whole numbers.
    """
    text = str(formula).strip()
    if not text:
        raise FormulaError("formula is empty.")
    totals: Dict[str, float] = {}
    for part in _HYDRATE.split(text):
        part = part.strip()
        if not part:
            continue
        multiplier, rest = _leading_multiplier(part)
        for element, count in _parse_group(rest).items():
            totals[element] = totals.get(element, 0.0) + count * multiplier
    if not totals:
        raise FormulaError(f"no elements found in {formula!r}.")
    return totals


def _leading_multiplier(part: str) -> Tuple[float, str]:
    match = re.match(r"^(\d+\.?\d*)(.*)$", part)
    if match and match.group(2):
        return float(match.group(1)), match.group(2)
    return 1.0, part


def _parse_group(text: str) -> Dict[str, float]:
    """Scan one formula fragment, keeping a stack of open parenthesis groups."""
    stack: List[Dict[str, float]] = [{}]
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        if char.isspace():
            i += 1
            continue
        if char in "([{":
            stack.append({})
            i += 1
            continue
        if char in ")]}":
            if len(stack) == 1:
                raise FormulaError(f"unbalanced parentheses in {text!r}.")
            group = stack.pop()
            i += 1
            count = _COUNT.match(text, i)
            factor = 1.0
            if count:
                factor = float(count.group(0))
                i = count.end()
            for key, value in group.items():
                stack[-1][key] = stack[-1].get(key, 0.0) + value * factor
            continue
        element = _ELEMENT.match(text, i)
        if not element or not element.group(1):
            raise FormulaError(
                f"unexpected character {char!r} at position {i} of {text!r}."
            )
        symbol, count_text = element.group(1), element.group(2)
        if symbol not in ATOMIC_WEIGHTS:
            raise FormulaError(f"unknown element symbol {symbol!r} in {text!r}.")
        amount = float(count_text) if count_text else 1.0
        stack[-1][symbol] = stack[-1].get(symbol, 0.0) + amount
        i = element.end()
    if len(stack) != 1:
        raise FormulaError(f"unbalanced parentheses in {text!r}.")
    return stack[0]


def molar_mass(atoms: Dict[str, float]) -> float:
    """Molar mass in g/mol; raises FormulaError on an unknown symbol."""
    total = 0.0
    for element, count in atoms.items():
        if element not in ATOMIC_WEIGHTS:
            raise FormulaError(f"no standard atomic weight for {element!r}.")
        total += ATOMIC_WEIGHTS[element] * count
    return total


def as_int_counts(atoms: Dict[str, float]) -> Dict[str, int]:
    """Whole-number counts, for the formulas that only make sense as integers."""
    out: Dict[str, int] = {}
    for element, count in atoms.items():
        if abs(count - round(count)) > 1e-9:
            raise FormulaError(
                f"{element} count {count:g} is not a whole number of atoms."
            )
        out[element] = int(round(count))
    return out
