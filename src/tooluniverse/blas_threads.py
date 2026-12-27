"""How many threads numpy's matrix library starts when ToolUniverse runs as a server."""

import os

_USER_SETTINGS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def one_blas_thread_unless_set() -> None:
    """Let OpenBLAS calculate in the calling thread, unless the user chose a number.

    OpenBLAS otherwise starts one thread per core, for numpy and again for scipy, and every
    tool call that runs at the same time hands work to all of them. They then wait for each
    other: grouping 400 genes took 16 times the processor time and twice as long.

    Call this only where a server starts: after the workspace's .env file is read, so a number
    given there counts, and before a tool loads numpy, which reads the setting only once.
    """

    if not any(os.environ.get(name) for name in _USER_SETTINGS):
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
