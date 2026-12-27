"""
DNA_primer_design

Design forward and reverse PCR primers for a target DNA region using the SantaLucia 1998 nearest-...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def DNA_primer_design(
    sequence: str,
    operation: Optional[str] = "primer_design",
    target_start: Optional[int] = None,
    target_end: Optional[int] = None,
    tm_target: Optional[float] = 60.0,
    product_size_min: Optional[int] = 100,
    product_size_max: Optional[int] = 1000,
    gc_min: Optional[float] = 40.0,
    gc_max: Optional[float] = 60.0,
    salt_mm: Optional[float] = 50.0,
    primer_conc_nm: Optional[float] = 250.0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Design forward and reverse PCR primers for a target DNA region using the SantaLucia 1998 nearest-...

    Parameters
    ----------
    operation : str
        Operation (optional; defaults to 'primer_design' for this tool).
    sequence : str
        DNA template sequence (A, T, G, C, N only). Must be at least 200 bp for good ...
    target_start : int
        0-based start position of the target region to amplify. Defaults to 0.
    target_end : int
        0-based end position of the target region to amplify. Defaults to sequence le...
    tm_target : float
        Target melting temperature in Celsius (default: 60.0°C).
    product_size_min : int
        Minimum acceptable PCR product size in bp (default: 100).
    product_size_max : int
        Maximum acceptable PCR product size in bp (default: 1000).
    gc_min : float
        Minimum acceptable primer GC%, 0-100 (default 40).
    gc_max : float
        Maximum acceptable primer GC%, 0-100 (default 60).
    salt_mm : float
        Monovalent cation (Na+/K+) concentration in mM used for the salt correction o...
    primer_conc_nm : float
        Total oligonucleotide concentration in nM used in the melting-temperature equ...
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
            "sequence": sequence,
            "target_start": target_start,
            "target_end": target_end,
            "tm_target": tm_target,
            "product_size_min": product_size_min,
            "product_size_max": product_size_max,
            "gc_min": gc_min,
            "gc_max": gc_max,
            "salt_mm": salt_mm,
            "primer_conc_nm": primer_conc_nm,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "DNA_primer_design",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["DNA_primer_design"]
