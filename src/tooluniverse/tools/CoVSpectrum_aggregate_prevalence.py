"""
CoVSpectrum_aggregate_prevalence

Count open SARS-CoV-2 genome samples in CoV-Spectrum (GenSpectrum LAPIS) matching Pango-lineage, ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CoVSpectrum_aggregate_prevalence(
    pango_lineage: Optional[str] = None,
    amino_acid_mutations: Optional[str] = None,
    nucleotide_mutations: Optional[str] = None,
    country: Optional[str] = None,
    region: Optional[str] = None,
    division: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    group_by: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Count open SARS-CoV-2 genome samples in CoV-Spectrum (GenSpectrum LAPIS) matching Pango-lineage, ...

    Parameters
    ----------
    pango_lineage : str
        Pango lineage, e.g. 'BA.5' or 'XBB.1.5'. Add trailing '*' to include sublinea...
    amino_acid_mutations : str
        Comma-separated amino-acid mutations to require, e.g. 'S:L452R,S:F486V'. Form...
    nucleotide_mutations : str
        Comma-separated nucleotide mutations to require, e.g. 'C241T,T670G'.
    country : str
        Country name, e.g. 'USA', 'Germany'. Case and accents are corrected against t...
    region : str
        World region, e.g. 'Europe', 'North America'. Case and accents are corrected ...
    division : str
        Sub-national division (US state / province), e.g. 'California'. Case and acce...
    date_from : str
        Earliest sample collection date, YYYY-MM-DD.
    date_to : str
        Latest sample collection date, YYYY-MM-DD.
    group_by : str
        Comma-separated grouping fields for the prevalence breakdown. Allowed: date, ...
    limit : int
        Max rows returned (1-100000). Omit to return all groups; aggregated row order...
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
            "amino_acid_mutations": amino_acid_mutations,
            "nucleotide_mutations": nucleotide_mutations,
            "country": country,
            "region": region,
            "division": division,
            "date_from": date_from,
            "date_to": date_to,
            "group_by": group_by,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CoVSpectrum_aggregate_prevalence",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CoVSpectrum_aggregate_prevalence"]
