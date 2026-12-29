"""
BMRB_search_chemical_shifts

Distribution of the assigned NMR chemical-shift values of one residue atom over ALL BMRB entries ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BMRB_search_chemical_shifts(
    comp_id: str,
    atom_id: str,
    shift: Optional[float] = None,
    threshold: Optional[float] = None,
    shift_low: Optional[float] = None,
    shift_high: Optional[float] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Distribution of the assigned NMR chemical-shift values of one residue atom over ALL BMRB entries ...

    Parameters
    ----------
    comp_id : str
        Residue/compound 3-letter code (e.g. 'HIS', 'ALA', 'GLY'). Nucleotides use 'A...
    atom_id : str
        Atom name within the residue (e.g. 'CA', 'CB', 'N', 'HA', 'H').
    shift : float
        Optional chemical-shift value (ppm) to centre the search on. Sent to BMRB, wh...
    threshold : float
        Optional half-width (ppm) of the window around 'shift'. The API's own default...
    shift_low : float
        Optional lower bound (ppm) on the chemical-shift value, applied here to every...
    shift_high : float
        Optional upper bound (ppm) on the chemical-shift value, applied here to every...
    limit : int
        Rows to return (default 100). All rows of a common atom are about 2 MB.
    offset : int
        First row to return; continue with next_offset while has_more is true.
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
            "comp_id": comp_id,
            "atom_id": atom_id,
            "shift": shift,
            "threshold": threshold,
            "shift_low": shift_low,
            "shift_high": shift_high,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BMRB_search_chemical_shifts",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BMRB_search_chemical_shifts"]
