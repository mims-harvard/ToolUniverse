"""
SolutionPrep_calculate

Solution-preparation chemistry. operation='dilution' solves C1*V1 = C2*V2 for the one value omitt...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SolutionPrep_calculate(
    operation: Optional[str] = "dilution",
    c1: Optional[float] = None,
    v1: Optional[float] = None,
    c2: Optional[float] = None,
    v2: Optional[float] = None,
    mass_g: Optional[float] = None,
    moles: Optional[float] = None,
    molarity: Optional[float] = None,
    volume_l: Optional[float] = None,
    molar_mass: Optional[float] = None,
    pka: Optional[float] = None,
    ph: Optional[float] = None,
    ratio: Optional[float] = None,
    total_concentration: Optional[float] = None,
    molar_mass_base: Optional[float] = None,
    molar_mass_acid: Optional[float] = None,
    value: Optional[float] = None,
    from_unit: Optional[str] = None,
    to_unit: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Solution-preparation chemistry. operation='dilution' solves C1*V1 = C2*V2 for the one value omitt...

    Parameters
    ----------
    operation : str
        Which calculation to run
    c1 : float
        dilution: stock concentration
    v1 : float
        dilution: stock volume
    c2 : float
        dilution: final concentration
    v2 : float
        dilution: final volume
    mass_g : float
        molarity: mass in grams
    moles : float
        molarity: amount in moles
    molarity : float
        molarity: concentration in mol/L
    volume_l : float
        molarity/buffer_ph: volume in litres
    molar_mass : float
        molarity/concentration_convert: molar mass in g/mol
    pka : float
        buffer_ph: acid pKa
    ph : float
        buffer_ph: target pH (give this or ratio)
    ratio : float
        buffer_ph: [conjugate base]/[acid] ratio (give this or ph)
    total_concentration : float
        buffer_ph: total buffer concentration (mol/L) to split into base and acid
    molar_mass_base : float
        buffer_ph: molar mass of the conjugate base, for its mass in grams
    molar_mass_acid : float
        buffer_ph: molar mass of the acid, for its mass in grams
    value : float
        concentration_convert: the concentration value to convert
    from_unit : str
        concentration_convert: source unit (M, mM, uM, nM, g/L, mg/mL, mg/L, ug/mL, n...
    to_unit : str
        concentration_convert: target unit (same set as from_unit)
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "operation": operation,
            "c1": c1,
            "v1": v1,
            "c2": c2,
            "v2": v2,
            "mass_g": mass_g,
            "moles": moles,
            "molarity": molarity,
            "volume_l": volume_l,
            "molar_mass": molar_mass,
            "pka": pka,
            "ph": ph,
            "ratio": ratio,
            "total_concentration": total_concentration,
            "molar_mass_base": molar_mass_base,
            "molar_mass_acid": molar_mass_acid,
            "value": value,
            "from_unit": from_unit,
            "to_unit": to_unit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SolutionPrep_calculate",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SolutionPrep_calculate"]
