"""
CoVSpectrum_lineage_mutations

Get characteristic amino-acid (default) or nucleotide mutations for a SARS-CoV-2 Pango lineage (o...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CoVSpectrum_lineage_mutations(
    pango_lineage: Optional[str] = None,
    mutation_type: Optional[str] = None,
    min_proportion: Optional[float] = None,
    amino_acid_mutations: Optional[str] = None,
    nucleotide_mutations: Optional[str] = None,
    country: Optional[str] = None,
    region: Optional[str] = None,
    division: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get characteristic amino-acid (default) or nucleotide mutations for a SARS-CoV-2 Pango lineage (o...

    Parameters
    ----------
    pango_lineage : str
        Pango lineage, e.g. 'BA.5'. Add trailing '*' to include sublineages.
    mutation_type : str
        'aminoAcid' (default) or 'nucleotide'.
    min_proportion : float
        Minimum fraction of covered samples carrying the mutation, 0-1 (default 0.8)....
    amino_acid_mutations : str
        Comma-separated amino-acid mutations to require in the sample set, e.g. 'S:L4...
    nucleotide_mutations : str
        Comma-separated nucleotide mutations to require in the sample set, e.g. 'C241T'.
    country : str
        Country name, e.g. 'USA'.
    region : str
        World region, e.g. 'Europe'.
    division : str
        Sub-national division (US state / province).
    date_from : str
        Earliest sample collection date, YYYY-MM-DD.
    date_to : str
        Latest sample collection date, YYYY-MM-DD.
    limit : int
        Max mutations returned (1-1000, default 100).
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
            "pango_lineage": pango_lineage,
            "mutation_type": mutation_type,
            "min_proportion": min_proportion,
            "amino_acid_mutations": amino_acid_mutations,
            "nucleotide_mutations": nucleotide_mutations,
            "country": country,
            "region": region,
            "division": division,
            "date_from": date_from,
            "date_to": date_to,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CoVSpectrum_lineage_mutations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CoVSpectrum_lineage_mutations"]
