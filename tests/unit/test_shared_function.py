"""What people get from a function that someone shares with @remote_tool."""

import asyncio
import json
import sys
import threading
import types
from collections import OrderedDict

import pytest

from tooluniverse import mcp_tool_registry as registry
from tooluniverse.shared_function import plain

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry, "_mcp_tool_registry", {})
    monkeypatch.setattr(registry, "_unported_tools", [])


def shared(function):
    """The function as `tu serve` runs it."""
    registry.remote_tool(function)
    run = registry._mcp_tool_registry[function.__name__]["class"]().run
    if asyncio.iscoroutinefunction(run):
        return lambda **arguments: asyncio.run(run(arguments))
    return lambda **arguments: run(arguments)


def at_the_same_time(run, count=4):
    answers = [None] * count

    def one(number):
        answers[number] = run(k=number)

    threads = [threading.Thread(target=one, args=(k,)) for k in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return answers


@pytest.fixture
def pyplot(monkeypatch):
    """pyplot's way of keeping figures, in small: CI does not install matplotlib."""

    class Gcf:
        figs = OrderedDict()

        @classmethod
        def destroy(cls, manager):
            if cls.figs.get(manager.num) is manager:
                cls.figs.pop(manager.num)

    def figure():
        number = max(Gcf.figs, default=0) + 1
        Gcf.figs[number] = types.SimpleNamespace(num=number, curves=[])
        Gcf.figs.move_to_end(number)
        return Gcf.figs[number]

    def current():
        return next(reversed(Gcf.figs.values())) if Gcf.figs else figure()

    helpers = types.ModuleType("matplotlib._pylab_helpers")
    helpers.Gcf = Gcf
    monkeypatch.setitem(sys.modules, "matplotlib._pylab_helpers", helpers)
    return types.SimpleNamespace(
        figure=figure, gcf=current, plot=lambda k: current().curves.append(k), Gcf=Gcf
    )


def test_two_callers_do_not_draw_into_each_others_figure(pyplot):
    everyone_has_a_figure = threading.Barrier(4)

    def curve(k: int):
        pyplot.figure()
        everyone_has_a_figure.wait(timeout=20)
        pyplot.plot(k)
        return {"k": k, "curves": pyplot.gcf().curves}

    answers = at_the_same_time(shared(curve))

    assert answers == [{"k": k, "curves": [k]} for k in range(4)]


def test_a_figure_left_open_is_not_drawn_on_by_the_next_call(pyplot):
    def curve(k: int):
        pyplot.plot(k)
        return pyplot.gcf().curves

    run = shared(curve)

    assert [run(k=1), run(k=2)] == [[1], [2]]
    assert len(pyplot.Gcf.figs) == 0


def test_figures_are_closed_when_the_function_fails_or_is_async(pyplot):
    async def later():
        pyplot.figure()
        await asyncio.sleep(0)
        return 1

    def fails():
        pyplot.figure()
        raise ValueError("dose must be positive")

    assert shared(later)() == 1
    with pytest.raises(ValueError, match="dose"):
        shared(fails)()
    assert len(pyplot.Gcf.figs) == 0


def test_a_figure_made_while_the_file_was_loaded_stays(pyplot):
    template = pyplot.figure()

    def use():
        return pyplot.gcf() is template

    run = shared(use)

    assert run() and run()


def test_pyplot_loaded_during_the_first_call(pyplot, monkeypatch):
    helpers = sys.modules["matplotlib._pylab_helpers"]
    monkeypatch.delitem(sys.modules, "matplotlib._pylab_helpers")

    def first(k: int):
        sys.modules["matplotlib._pylab_helpers"] = helpers
        pyplot.plot(k)
        return pyplot.gcf().curves

    run = shared(first)

    assert [run(k=1), run(k=2)] == [[1], [2]]


def test_row_names_of_a_table_are_kept():
    pd = pytest.importorskip("pandas")

    def genes():
        return {"table": pd.DataFrame({"p": [0.1, 0.2]}, index=["TP53", "MYC"])}

    assert shared(genes)() == {
        "table": [{"index": "TP53", "p": 0.1}, {"index": "MYC", "p": 0.2}]
    }


def test_names_of_a_series_are_kept():
    pd = pytest.importorskip("pandas")

    assert plain(pd.Series([0.9, 0.1], index=["TP53", "MYC"])) == {
        "TP53": 0.9,
        "MYC": 0.1,
    }
    assert plain(pd.Series([1, 2], index=["a", "a"], name="n")) == [
        {"index": "a", "n": 1},
        {"index": "a", "n": 2},
    ]


def test_counted_rows_get_no_names():
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"gene": ["A", "B"], "n": pd.array([5, None], dtype="Int64")})

    def table():
        return frame

    assert shared(table)() == {
        "result": [{"gene": "A", "n": 5}, {"gene": "B", "n": None}]
    }
    assert plain(frame.n) == [5, None]


def test_what_was_counted_is_kept():
    """value_counts() of cluster numbers answered the counts without the clusters."""
    pd = pytest.importorskip("pandas")

    assert plain(pd.Series([3, 3, 1]).value_counts()) == {3: 2, 1: 1}


def test_a_grouped_table_keeps_its_groups_and_columns():
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"arm": ["a", "a", "b"], "x": [1, 3, 5]})

    rows = plain(frame.groupby("arm").agg({"x": ["mean", "max"]}))

    assert rows == [
        {"arm": "a", "x, mean": 2.0, "x, max": 3},
        {"arm": "b", "x, mean": 5.0, "x, max": 5},
    ]


def test_counts_with_numpy_keys_are_an_answer():
    """dict(zip(*np.unique(x, return_counts=True))) lost the whole answer."""
    np = pytest.importorskip("numpy")

    def counts():
        return dict(zip(*np.unique([3, 3, 7], return_counts=True)))

    assert json.loads(json.dumps(shared(counts)(), default=int)) == {"3": 2, "7": 1}


@pytest.mark.parametrize("names", [[False, True], [0.0, 1.0]])
def test_names_that_equal_a_count_are_still_names(names):
    """Python says [False, True] == [0, 1]; counts per yes/no or per dose lost their names."""
    pd = pytest.importorskip("pandas")

    assert plain(pd.Series([7, 9], index=names)) == dict(zip(names, [7, 9]))


@pytest.mark.parametrize(
    "columns, sent",
    [
        (["a", "a", "a (2)"], {"a": 1, "a (3)": 2, "a (2)": 3}),
        ([1, "1", "b"], {1: 1, "1 (2)": 2, "b": 3}),
        (["a", "b", "index"], {"index (row name)": "TP53", "a": 1, "b": 2, "index": 3}),
    ],
)
def test_no_column_is_lost_to_one_of_the_same_name(columns, sent):
    pd = pytest.importorskip("pandas")
    index = ["TP53"] if "index" in columns else None

    rows = json.loads(
        json.dumps(plain(pd.DataFrame([[1, 2, 3]], columns=columns, index=index)))
    )

    assert rows == [{str(name): value for name, value in sent.items()}]


def test_a_function_that_draws_can_be_shared_without_matplotlib(monkeypatch):
    monkeypatch.setitem(sys.modules, "matplotlib", None)
    monkeypatch.setitem(sys.modules, "matplotlib._pylab_helpers", None)

    def curve(k: int):
        import matplotlib.pyplot as plt

        return plt.figure()

    with pytest.raises(ImportError, match="matplotlib"):
        shared(curve)(k=1)


def test_a_dict_is_an_answer_without_pandas_and_numpy(monkeypatch):
    monkeypatch.setitem(sys.modules, "pandas", None)
    monkeypatch.setitem(sys.modules, "numpy", None)

    def numbers():
        return {"a": (1, 2.5), "b": [{"c": None}]}

    assert shared(numbers)() == {"a": (1, 2.5), "b": [{"c": None}]}


@pytest.mark.parametrize("value", [{"a": [1, "x", None]}, [1.5], "text", 3, None])
def test_everything_else_is_left_as_it_was(value):
    assert plain(value) == value
