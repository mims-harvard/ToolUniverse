"""
CancerPrognosis_get_survival_data

Retrieve patient-level OS and DFS data (and PFS or DSS with endpoint) from a TCGA or cBioPortal s...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CancerPrognosis_get_survival_data(
    operation: Optional[str] = "get_survival_data",
    cancer: Optional[str] = None,
    cancer_type: Optional[str] = None,
    study_id: Optional[str] = None,
    max_patients: Optional[int] = None,
    patient_offset: Optional[int] = 0,
    endpoint: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve patient-level OS and DFS data (and PFS or DSS with endpoint) from a TCGA or cBioPortal s...

    Parameters
    ----------
    operation : str
        Operation type
    cancer : str
        TCGA cancer type abbreviation (e.g., 'BRCA', 'LUAD', 'COAD', 'GBM', 'COADREAD...
    cancer_type : str
        Alias for cancer. TCGA cancer type abbreviation (e.g., 'BRCA', 'LUAD', 'COAD'...
    study_id : str
        Alias for cancer. cBioPortal study ID (e.g., 'brca_tcga', 'coadread_tcga', 'l...
    max_patients : int
        Maximum number of patient records to return (default 500, max 2000)
    patient_offset : int
        Zero-based offset applied independently to the sorted OS and DFS patient lists.
    endpoint : str
        Also return the patients of this endpoint, e.g. 'PFS' (progression-free) or '...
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
            "cancer": cancer,
            "cancer_type": cancer_type,
            "study_id": study_id,
            "max_patients": max_patients,
            "patient_offset": patient_offset,
            "endpoint": endpoint,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CancerPrognosis_get_survival_data",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CancerPrognosis_get_survival_data"]
