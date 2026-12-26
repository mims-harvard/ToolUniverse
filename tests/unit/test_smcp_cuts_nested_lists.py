"""An answer that is too long loses rows, wherever in it the lists are.

Only a list at the top level used to be cut. Most tools return ``{"data": {"rows": [...]}}``,
so most long answers came back as the first characters of their JSON, as text.
"""

import json
import random

import numpy as np
import pytest

from tooluniverse import smcp

pytestmark = pytest.mark.unit

CAP = smcp.MAX_RESPONSE_CHARS


def cut(value, cap=CAP):
    out = smcp._truncate_response(
        value,
        value if isinstance(value, str) else smcp._dump(value),
        cap,
        persist_full_result=False,
    )
    assert len(out) <= cap
    return json.loads(out)


def rows(count, chars=100):
    return [{"id": i, "text": "x" * chars} for i in range(count)]


def test_a_nested_list_keeps_whole_rows_and_says_how_many_there_were():
    reply = cut({"status": "success", "data": {"count": 5000, "hits": rows(5000)}})
    assert "_preview" not in reply
    n = reply["_rows_per_list"]
    assert reply["data"]["hits"] == rows(n)
    assert reply["_truncated"] is True
    assert reply["_full_lengths"] == {"data.hits": 5000}
    assert reply["data"]["count"] == 5000
    # Another row would not have fitted.
    assert CAP - len(smcp._dump(reply)) < len(smcp._dump(rows(n + 1)[-1])) + 1


def test_lists_that_belong_together_are_cut_to_the_same_length():
    names = [f"gene{i}" for i in range(9000)]
    data = {"names": names, "values": list(range(9000)), "units": ["nM"] * 30}
    reply = cut({"data": data})
    n = reply["_rows_per_list"]
    assert reply["data"] == {
        "names": names[:n],
        "values": list(range(n)),
        "units": ["nM"] * 30,
    }
    assert set(reply["_full_lengths"]) == {"data.names", "data.values"}


def test_coordinates_and_short_table_rows_stay_whole():
    points = [{"xyz": [1.5, 2.5, i], "text": "x" * 45_000} for i in range(9)]
    reply = cut({"data": {"points": points}})
    assert reply["_rows_per_list"] == 2
    assert reply["data"]["points"] == points[:2]


def test_short_lists_are_cut_too_when_nothing_else_makes_room():
    data = {f"gene{i}": [f"term{j}{i}" for j in range(10)] for i in range(2000)}
    reply = cut({"data": data})
    assert len(reply["data"]) == 2000
    assert len(reply["_full_lengths"]) == 20
    assert reply["_more_cut_lists"] == 1980


def test_top_level_lists_keep_the_fields_they_had():
    reply = cut({"data": rows(5000)})
    assert reply["_data_showing"] == len(reply["data"]) == reply["_rows_per_list"]
    assert reply["_data_total"] == 5000
    reply = cut([{"refs": list(range(1000, 9000)), "id": i} for i in range(3)] * 20)
    assert reply["_showing"] == len(reply["data"]) == 60
    assert reply["_total"] == 60
    assert reply["_full_lengths"] == {"[].refs": 8000}


def test_an_answer_that_is_json_text_is_cut_like_any_other():
    value = {"data": {"hits": rows(5000)}}
    reply = cut(json.dumps(value, separators=(",", ":")))
    assert reply == cut(value)
    assert reply["data"]["hits"]


@pytest.mark.parametrize(
    "value",
    [
        {"data": {"sequence": "A" * 200_000, "hits": rows(50)}},
        {"data": {f"key{i}": "x" * 30 for i in range(9000)}},
        "not JSON " * 20_000,
    ],
)
def test_the_text_preview_is_left_for_answers_without_rows_to_drop(value):
    serialized = smcp._dump({"result": value} if isinstance(value, str) else value)
    out = smcp._truncate_response(value, serialized, CAP, persist_full_result=False)
    assert len(out) <= CAP
    assert json.loads(out)["_preview"]


def test_the_tools_own_note_survives():
    assert cut({"_note": "mine", "data": rows(5000)})["_note"] == "mine"


def test_the_answer_is_written_once_not_once_per_try(monkeypatch):
    written = []
    dump = smcp._dump

    def counting(value):
        text = dump(value)
        written.append(len(text))
        return text

    value = {"data": {"hits": rows(20_000)}}
    serialized = dump(value)
    monkeypatch.setattr(smcp, "_dump", counting)
    smcp._truncate_response(value, serialized, CAP, persist_full_result=False)
    assert sum(size > CAP // 2 for size in written) == 1


def random_value(rng, depth=0):
    kind = rng.randrange(9 if depth < 3 else 5)
    if kind == 0:
        return rng.choice([None, True, False, float("nan"), 1e30, -7, 0.1])
    if kind == 1:
        return rng.choice(["", 'quo"te\\', "é\n\t\x01", "日本", "\u2028", "x" * 90])
    if kind == 2:
        return np.arange(rng.randrange(30)) * 1.5
    if kind == 3:
        return set(range(rng.randrange(4)))
    if kind == 4:
        return np.float32(1.1)
    count = rng.randrange(25)
    if kind < 7:
        keys = [rng.choice(["k", 'é"', 3, None, 2.5, True]) for _ in range(count)]
        return {
            f"{k}{i}" if i % 2 else k: random_value(rng, depth + 1)
            for i, k in enumerate(keys)
        }
    items = [random_value(rng, depth + 1) for _ in range(count)]
    return items if kind == 7 else tuple(items)


@pytest.mark.parametrize("spare_short", [True, False])
def test_the_counted_length_is_the_length_written(spare_short):
    rng = random.Random(1)
    checked = 0
    for _ in range(60):
        value = random_value(rng)
        counter = smcp._RowCounter(value, 20_000, spare_short)
        for n, length in enumerate(counter.lengths[1:], start=1):
            kept = smcp._keep_rows(value, n, spare_short)
            assert length == len(smcp._dump(kept))
            checked += 1
    assert checked > 200


def test_a_cut_list_with_a_path_too_long_to_print_is_counted():
    reply = cut({"short": list(range(20_000)), "k" * 250: list(range(20_000))})
    assert reply["_full_lengths"] == {"short": 20_000}
    assert reply["_more_cut_lists"] == 1


def test_half_an_emoji_in_kept_rows_counts_toward_the_limit():
    texts = ["\ud83e" * 20 + "x" * 40] * 3000
    kept = cut({"rows": texts})["rows"]
    assert len(kept) > 500 and kept == texts[: len(kept)]
