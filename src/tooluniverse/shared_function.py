"""How a ``@remote_tool`` function is run: its own plots for each call, and an answer that is
complete when it is written as JSON.
"""

import contextlib
import inspect
import sys
from contextvars import ContextVar
from typing import Any, Iterator, Optional

# Values that need no change, by far the most frequent ones.
_PLAIN = (str, int, float, bool, type(None))

_call_figures: ContextVar[Optional[Any]] = ContextVar("call_figures", default=None)


class _FiguresOfTheCall:
    """pyplot's list of open figures, separate for each call.

    pyplot has one list, and its last figure is the one that `plt.plot()` draws on, whichever
    thread asks. Calls of a shared tool run at the same time, so one person's curve was drawn into
    another's figure; a figure left open got the curves of every later call.
    """

    def __init__(self, everyone: Any):
        self.everyone = everyone

    def _now(self) -> Any:
        figures = _call_figures.get()
        return self.everyone if figures is None else figures

    def __getattr__(self, name: str) -> Any:
        return getattr(self._now(), name)

    def __iter__(self):
        return iter(self._now())

    def __len__(self) -> int:
        return len(self._now())

    def __contains__(self, number: Any) -> bool:
        return number in self._now()

    def __getitem__(self, number: Any) -> Any:
        return self._now()[number]

    def __setitem__(self, number: Any, manager: Any) -> None:
        self._now()[number] = manager

    def __delitem__(self, number: Any) -> None:
        del self._now()[number]


def _figures() -> Optional[_FiguresOfTheCall]:
    """pyplot's list of figures, made separate for each call; None while pyplot is not loaded."""
    helpers = sys.modules.get("matplotlib._pylab_helpers")
    keeper = getattr(helpers, "Gcf", None)
    if not hasattr(keeper, "figs"):
        return None
    if not isinstance(keeper.figs, _FiguresOfTheCall):
        keeper.figs = _FiguresOfTheCall(keeper.figs)
    return keeper.figs


def prepare(function: Any) -> None:
    """Load pyplot's list now if the function imports pyplot itself, so its first call has its own."""
    code = getattr(inspect.unwrap(function), "__code__", None)
    names = getattr(code, "co_names", ())
    if any(name.partition(".")[0] in ("matplotlib", "seaborn") for name in names):
        # matplotlib is an extra. Without it nothing is prepared, sharing the function still works,
        # and its own import says what is missing when it is called.
        try:
            import matplotlib._pylab_helpers  # noqa: F401
        except Exception:  # not installed, or broken in the owner's environment
            pass


@contextlib.contextmanager
def own_plots() -> Iterator[None]:
    """Give the call its own figures, and close those it leaves open: a tool runs for weeks.

    A returned figure can still be drawn after it is closed.
    """
    figures = _figures()
    if figures is None:
        try:
            yield
        finally:
            figures = _figures()
            if figures is not None:  # loaded during the call: all figures are from it
                _close(list(figures.everyone.values()))
        return
    # Figures made while the file was loaded stay visible to every call, as before.
    before = list(figures.everyone.values())
    token = _call_figures.set(figures.everyone.copy())
    try:
        yield
    finally:
        _close(
            [one for one in figures.values() if all(one is not old for old in before)]
        )
        _call_figures.reset(token)


def _close(managers: list) -> None:
    keeper = sys.modules["matplotlib._pylab_helpers"].Gcf
    for manager in managers:
        with contextlib.suppress(Exception):
            keeper.destroy(manager)


def _is_a(value: Any, module: str, name: str) -> bool:
    """isinstance without importing the library: without it loaded there is no such object."""
    kind = getattr(sys.modules.get(module), name, None)
    return isinstance(kind, type) and isinstance(value, kind)


def _key(key: Any) -> Any:
    """A dict key that JSON takes. One numpy integer as key lost the whole answer."""
    if isinstance(key, _PLAIN):
        return key
    if isinstance(key, tuple):  # columns of a table with several header rows
        return ", ".join(str(part) for part in key if part != "")
    item = getattr(key, "item", None)
    return _key(item()) if callable(item) and not getattr(key, "ndim", 0) else str(key)


def _has_row_names(index: Any) -> bool:
    """False when the rows are just counted: 0, 1, 2 …"""
    if any(name is not None for name in index.names):
        return True
    names = index.tolist()
    # Python says [False, True] == [0.0, 1.0] == [0, 1], and those are names.
    return any(type(name) is not int for name in names) or names != list(
        range(len(names))
    )


def _all_different(names: list) -> list:
    """Column names with a number behind repeated ones: a row keeps only one value for each name."""
    taken = {str(name) for name in names}  # 1 and "1" are the same name in JSON
    seen = set()
    for place, name in enumerate(names):
        number = 1
        while str(name) in seen or (number > 1 and str(name) in taken):
            number += 1
            name = f"{names[place]} ({number})"
        seen.add(str(name))
        names[place] = name
    return names


def _table(frame: Any) -> list:
    """The rows of a pandas table. Row names, often the genes, come first in each row."""
    columns = _all_different([_key(name) for name in frame.columns])
    rows = frame.set_axis(columns, axis=1).to_dict(orient="records")
    if not _has_row_names(frame.index):
        return rows
    levels = frame.index.nlevels
    labels = []
    for place, name in enumerate(frame.index.names):
        label = (
            ("index" if levels == 1 else f"index {place + 1}") if name is None else name
        )
        label = _key(label)
        labels.append(f"{label} (row name)" if label in columns else label)
    labels = _all_different(labels)
    names = [name if levels > 1 else (name,) for name in frame.index]
    return [{**dict(zip(labels, name)), **row} for name, row in zip(names, rows)]


def plain(value: Any) -> Any:
    """The answer with tables and dict keys as JSON can hold them; everything else as it was."""
    if isinstance(value, _PLAIN):
        return value
    if value is getattr(sys.modules.get("pandas"), "NA", _PLAIN):
        return None
    if isinstance(value, dict):
        return {_key(key): plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    if isinstance(value, tuple):
        return tuple(plain(item) for item in value)
    if _is_a(value, "pandas", "DataFrame"):
        return plain(_table(value))
    if _is_a(value, "pandas", "Series"):
        if not _has_row_names(value.index):
            return plain(value.tolist())
        names = [_key(name) for name in value.index]
        if len({str(name) for name in names}) == len(names):
            return plain(dict(zip(names, value.tolist())))
        return plain(
            _table(value.to_frame("value" if value.name is None else value.name))
        )
    return value


def answer(value: Any) -> Any:
    """What the function returned, ready to send. A lone table stays under "result", as it was."""
    said = plain(value)
    if _is_a(value, "pandas", "DataFrame") or _is_a(value, "pandas", "Series"):
        return {"result": said}
    return said
