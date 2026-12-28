"""
cBioPortal_get_clinical_data

Get clinical data of a study. Name a clinical attribute (e.g. OS_STATUS, OS_MONTHS, AGE, CANCER_T...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def cBioPortal_get_clinical_data(
    study_id: str,
    clinical_attribute_id: Optional[str] = None,
    page_size: Optional[int] = 100,
    clinical_data_type: Optional[str] = None,
    page_number: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get clinical data of a study. Name a clinical attribute (e.g. OS_STATUS, OS_MONTHS, AGE, CANCER_T...

    Parameters
    ----------
    study_id : str
        Cancer study ID
    clinical_attribute_id : str
        Clinical attribute ID to return, e.g. 'OS_STATUS' (from cBioPortal_get_clinic...
    page_size : int
        Number of records to return
    clinical_data_type : str
        Which attributes to list when no clinical_attribute_id is given. Default SAMPLE.
    page_number : int
        0-based page index, used with page_size
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "study_id": study_id,
            "clinical_attribute_id": clinical_attribute_id,
            "page_size": page_size,
            "clinical_data_type": clinical_data_type,
            "page_number": page_number,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "cBioPortal_get_clinical_data",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["cBioPortal_get_clinical_data"]
