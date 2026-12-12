"""
AFLOW_search_materials

Screen AFLOW's DFT-computed inorganic materials (3.5M+ compounds) by chemical system and property...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AFLOW_search_materials(
    elements: list[str],
    nspecies: Optional[int] = None,
    spacegroup: Optional[int] = None,
    band_gap_min: Optional[float] = None,
    band_gap_max: Optional[float] = None,
    formation_energy_min: Optional[float] = None,
    formation_energy_max: Optional[float] = None,
    catalog: Optional[str] = None,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Screen AFLOW's DFT-computed inorganic materials (3.5M+ compounds) by chemical system and property...

    Parameters
    ----------
    elements : list[str]
        Chemical element symbols that must ALL be present in the compound, e.g. ['Fe'...
    nspecies : int
        Exact number of distinct elements the compound must contain (>= len(elements)...
    spacegroup : int
        Relaxed space-group number filter (1-230), e.g. 225 (Fm-3m / rock-salt & FCC)...
    band_gap_min : float
        Minimum DFT band gap Egap in eV (>=). Use with band_gap_max for a window; e.g...
    band_gap_max : float
        Maximum DFT band gap Egap in eV (<=).
    formation_energy_min : float
        Minimum formation enthalpy per atom (enthalpy_formation_atom, eV/atom, >=). V...
    formation_energy_max : float
        Maximum formation enthalpy per atom (eV/atom, <=). e.g. -0.5 keeps only clear...
    catalog : str
        Restrict to an AFLOW catalog: 'icsd' = structures from the experimental ICSD;...
    page : int
        1-based page number (default 1). Continue with metadata.next_page while metad...
    page_size : int
        Results per page, 1-100 (default 20).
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
            "elements": elements,
            "nspecies": nspecies,
            "spacegroup": spacegroup,
            "band_gap_min": band_gap_min,
            "band_gap_max": band_gap_max,
            "formation_energy_min": formation_energy_min,
            "formation_energy_max": formation_energy_max,
            "catalog": catalog,
            "page": page,
            "page_size": page_size,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AFLOW_search_materials",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AFLOW_search_materials"]
