"""Tool configs that keep their nested values packed until something reads them.

The nested values of the configs (input and return schemas, examples, settings) are
most of the memory of the loaded catalogue: hundreds of thousands of small objects
for 2,900 tools, of which a process reads the few that belong to the tools it calls.
A ``ToolRecord`` is the config dict with each filled dict or list in it held as
bytes. Reading such a value, by any of the ways a dict is read, puts the ordinary
one back in its place, so a caller that changes it changes the record as before.

Code that looks at a nested value of *every* tool should use ``peek``,
``snapshot`` or ``copy_fields`` instead, which leave the record packed; otherwise one pass over the
catalogue brings all those objects back for good.
"""

import copy
import marshal
import os
import sys
import threading
from typing import Any, Dict, List

import yaml

# Held for the exchange of one stored value, never while anything is unpacked.
_EXCHANGE = threading.RLock()


def _new_lock_in_child() -> None:
    """A thread that held the lock during a fork does not exist in the child to free it."""
    global _EXCHANGE
    _EXCHANGE = threading.RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_new_lock_in_child)

_pydantic_serializer: Any = None


class _Packed:
    """A JSON value in marshal's format, which is several times faster than json here.

    It prints and compares as the value, because C code prints, compares and copies
    a dict's storage without asking the record.
    """

    __slots__ = ()

    def load(self) -> Any:
        raise NotImplementedError

    def __repr__(self) -> str:
        return repr(self.load())

    __str__ = __repr__

    def __eq__(self, other: Any) -> Any:
        return self.load() == (other.load() if isinstance(other, _Packed) else other)

    def __ne__(self, other: Any) -> Any:
        return not self == other

    __hash__ = None  # type: ignore[assignment]

    @property
    def __pydantic_serializer__(self) -> Any:
        """pydantic reads a dict's storage directly, without asking the record,
        so what it finds there has to say how it is serialized."""
        global _pydantic_serializer
        if _pydantic_serializer is None:
            from pydantic_core import SchemaSerializer, core_schema

            _pydantic_serializer = SchemaSerializer(
                core_schema.any_schema(
                    serialization=core_schema.plain_serializer_function_ser_schema(
                        lambda packed: packed.load()
                    )
                )
            )
        return _pydantic_serializer


class _Bytes(_Packed, bytes):
    """A packed value in the memory of this process."""

    __slots__ = ()

    def load(self) -> Any:
        return marshal.loads(self)


class _Mapped(_Packed):
    """A packed value inside the prepared catalogue file, see catalog_file.py."""

    __slots__ = ("block", "start")

    def __init__(self, block: memoryview, start: int) -> None:
        self.block = block
        self.start = start

    def load(self) -> Any:
        # marshal stops at the end of the value and ignores what follows.
        return marshal.loads(self.block[self.start :])

    def __reduce__(self) -> Any:
        return _Bytes, (marshal.dumps(self.load()),)


class ToolRecord(Dict[str, Any]):
    """A tool config. See the module docstring."""

    __slots__ = ()

    def _unpack_one(self, key: str, packed: _Packed) -> Any:
        value = packed.load()
        with _EXCHANGE:
            # Another thread may have put its own copy there meanwhile, and may
            # already have changed it: everybody has to get that one.
            current = dict.get(self, key, value)
            if current is packed:
                dict.__setitem__(self, key, value)
                return value
        return current

    def unpack(self) -> "ToolRecord":
        """Make the stored values the ordinary ones."""
        for key, value in list(dict.items(self)):
            if isinstance(value, _Packed):
                self._unpack_one(key, value)
        return self

    def snapshot(self) -> Dict[str, Any]:
        """An ordinary dict of the same values, leaving this record packed.

        The packed values are the snapshot's own; the others are shared.
        """
        return {
            key: value.load() if isinstance(value, _Packed) else value
            for key, value in list(dict.items(self))
        }

    def __getitem__(self, key: str) -> Any:
        value = dict.__getitem__(self, key)
        return self._unpack_one(key, value) if isinstance(value, _Packed) else value

    def get(self, key: str, default: Any = None) -> Any:
        value = dict.get(self, key, default)
        return self._unpack_one(key, value) if isinstance(value, _Packed) else value

    def __iter__(self):
        # Overridden, though it changes nothing, because it is what makes
        # dict(record), {**record} and other.update(record) read the values
        # through __getitem__ instead of copying the storage.
        return dict.__iter__(self)

    def items(self):
        return dict.items(self.unpack())

    def values(self):
        return dict.values(self.unpack())

    def copy(self) -> Dict[str, Any]:
        return dict(self)

    def pop(self, *args: Any) -> Any:
        value = dict.pop(self, *args)
        return value.load() if isinstance(value, _Packed) else value

    def popitem(self) -> Any:
        key, value = dict.popitem(self)
        return key, value.load() if isinstance(value, _Packed) else value

    def setdefault(self, key: str, default: Any = None) -> Any:
        value = dict.setdefault(self, key, default)
        return self._unpack_one(key, value) if isinstance(value, _Packed) else value

    def __or__(self, other: Any) -> Any:
        return dict(self) | other if isinstance(other, dict) else NotImplemented

    def __ror__(self, other: Any) -> Any:
        return other | dict(self) if isinstance(other, dict) else NotImplemented

    def __copy__(self) -> Dict[str, Any]:
        return dict(self)

    def __deepcopy__(self, memo: Dict[int, Any]) -> "ToolRecord":
        # The packed bytes cannot change, so the copy shares them.
        made = memo[id(self)] = ToolRecord()
        for key, value in list(dict.items(self)):
            if not isinstance(value, _Packed):
                value = copy.deepcopy(value, memo)
            dict.__setitem__(made, key, value)
        return made

    def __reduce_ex__(self, protocol: Any) -> Any:
        return dict, (dict(self),)


def _represent(dumper: Any, record: ToolRecord) -> Any:
    return dumper.represent_dict(record)


# yaml looks a type up by name and refuses a dict subclass it was not told about.
yaml.representer.SafeRepresenter.add_representer(ToolRecord, _represent)
yaml.representer.Representer.add_representer(ToolRecord, _represent)


# The functions below take any config: tools that a user registers are plain dicts.


def peek(config: Dict[str, Any], key: str, default: Any = None) -> Any:
    """``config.get(key, default)`` for reading only: the record stays packed.

    A packed value comes back as a copy of the caller's own, any other as the live
    one, so a change made to it may or may not reach the record.
    """
    if not isinstance(config, ToolRecord):
        return config.get(key, default)
    value = dict.get(config, key, default)
    return value.load() if isinstance(value, _Packed) else value


def is_filled(config: Dict[str, Any], key: str) -> bool:
    """``bool(config.get(key))`` without unpacking: only filled values are packed."""
    if not isinstance(config, ToolRecord):
        return bool(config.get(key))
    return bool(dict.get(config, key))


def snapshot(config: Dict[str, Any]) -> Dict[str, Any]:
    """A shallow copy of a config as an ordinary dict, leaving a record packed."""
    return config.snapshot() if isinstance(config, ToolRecord) else dict(config)


def copy_fields(config: Dict[str, Any], keys: List[str]) -> Dict[str, Any]:
    """Deep copies of those of the keys that the config has, leaving it packed."""
    if not isinstance(config, ToolRecord):
        return {key: copy.deepcopy(config[key]) for key in keys if key in config}
    return {
        key: value.load() if isinstance(value, _Packed) else copy.deepcopy(value)
        for key in keys
        if key in config
        for value in (dict.get(config, key),)
    }


def pack_records(configs: List[Any]) -> List[Any]:
    """The same list of configs, each dict in it replaced by a packed record.

    For configs that were read from JSON. A value that marshal cannot hold stays as
    it is, but marshal turns some buffers, such as a bytearray, into bytes.
    """
    # Many tools of one file have equal annotations, settings and so on.
    packed: Dict[bytes, _Bytes] = {}

    def pack(value: Any) -> Any:
        if not value or type(value) not in (dict, list):
            return value
        try:
            data = marshal.dumps(value)
        except ValueError:
            return value
        return packed.get(data) or packed.setdefault(data, _Bytes(data))

    return [
        ToolRecord(
            {
                sys.intern(key) if type(key) is str else key: pack(value)
                for key, value in config.items()
            }
        )
        if type(config) is dict
        else config
        for config in configs
    ]
