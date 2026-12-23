"""
NvidiaNIM_vista3d

UNAVAILABLE (checked 2026-12-23): NVIDIA ended this hosted endpoint's life on 2026-08-25 and it n...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NvidiaNIM_vista3d(
    image: str,
    prompts: Optional[dict[str, Any]] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> str | dict[str, Any]:
    """
    UNAVAILABLE (checked 2026-12-23): NVIDIA ended this hosted endpoint's life on 2026-08-25 and it n...

    Parameters
    ----------
    image : str
        URL to NIfTI or NRRD CT image file
    prompts : dict[str, Any]
        Segmentation prompts: classes and optional point coordinates
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    str | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v for k, v in {"image": image, "prompts": prompts}.items() if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NvidiaNIM_vista3d",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NvidiaNIM_vista3d"]
