"""
IDC_get_cohort_manifest

List the DICOM series in an IDC cohort defined by filters, paginated. Each series row carries col...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IDC_get_cohort_manifest(
    collection_id: Optional[list[str]] = None,
    modality: Optional[list[str]] = None,
    body_part_examined: Optional[list[str]] = None,
    extra_terms: Optional[dict[str, Any]] = None,
    analysis_results: Optional[str] = None,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the DICOM series in an IDC cohort defined by filters, paginated. Each series row carries col...

    Parameters
    ----------
    collection_id : list[str]
        IDC collection id(s) such as 'tcga_brca' or 'nlst' (see IDC_list_collections).
    modality : list[str]
        DICOM Modality code(s): CT, MR, PT, SEG, MG, RTSTRUCT, etc.
    body_part_examined : list[str]
        DICOM BodyPartExamined value(s), usually uppercase: BREAST, LUNG, PROSTATE, etc.
    extra_terms : dict[str, Any]
        Advanced: additional IDC term filters mapping a DICOM/index attribute name to...
    analysis_results : str
        'include' (default), 'exclude' (original data only) or 'only' (analysis resul...
    page : int
        Zero-based page index (default 0).
    page_size : int
        Number of series rows per page (default 50).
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
            "collection_id": collection_id,
            "modality": modality,
            "body_part_examined": body_part_examined,
            "extra_terms": extra_terms,
            "analysis_results": analysis_results,
            "page": page,
            "page_size": page_size,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IDC_get_cohort_manifest",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IDC_get_cohort_manifest"]
