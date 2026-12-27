"""Tool configs that keep their return schema packed until something reads it.

``return_schema`` is two thirds of the memory of the loaded catalogue: about
300,000 small objects for 2,900 tools, of which a process reads the few that
belong to the tools it calls. A ``ToolRecord`` is the config dict with that value
held as bytes. Reading it, by any of the ways a dict is read, puts the ordinary
dict back in its place, so a caller that changes it changes the record as before.
"""

import copy
import marshal
from typing import Any, Dict, List

import yaml

PACKED_FIELD = "return_schema"


class _Packed:
    """A JSON value as bytes. marshal is several times faster than json here and
    never leaves this process, so its format changing with Python is no concern."""

    __slots__ = ("data",)

    def __init__(self, value: Any) -> None:
        self.data = marshal.dumps(value)

    def load(self) -> Any:
        return marshal.loads(self.data)

    @property
    def __pydantic_serializer__(self) -> Any:
        """pydantic reads a dict's storage directly, without asking the record,
        so what it finds there has to say how it is serialized."""
        from pydantic_core import SchemaSerializer, core_schema

        value = self.load()
        return SchemaSerializer(
            core_schema.any_schema(
                serialization=core_schema.plain_serializer_function_ser_schema(
                    lambda _: value
                )
            )
        )


class ToolRecord(Dict[str, Any]):
    """A tool config. See the module docstring."""

    __slots__ = ()

    def pack(self) -> "ToolRecord":
        value = dict.get(self, PACKED_FIELD)
        if value and type(value) is dict:
            dict.__setitem__(self, PACKED_FIELD, _Packed(value))
        return self

    def unpack(self) -> "ToolRecord":
        """Make the stored values the ordinary ones."""
        packed = dict.get(self, PACKED_FIELD)
        if type(packed) is _Packed:
            value = packed.load()
            # Another thread may have unpacked it meanwhile: keep that one.
            if dict.get(self, PACKED_FIELD) is packed:
                dict.__setitem__(self, PACKED_FIELD, value)
        return self

    def snapshot(self) -> Dict[str, Any]:
        """An ordinary dict of the same values, leaving this record packed.

        The packed value is the snapshot's own; the others are shared.
        """
        return {
            key: value.load() if type(value) is _Packed else value
            for key, value in dict.items(self)
        }

    def __getitem__(self, key: str) -> Any:
        value = dict.__getitem__(self, key)
        if type(value) is _Packed:
            return dict.__getitem__(self.unpack(), key)
        return value

    def get(self, key: str, default: Any = None) -> Any:
        value = dict.get(self, key, default)
        if type(value) is _Packed:
            return dict.get(self.unpack(), key, default)
        return value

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
        return dict.pop(self.unpack(), *args)

    def popitem(self) -> Any:
        return dict.popitem(self.unpack())

    def setdefault(self, key: str, default: Any = None) -> Any:
        return dict.setdefault(self.unpack(), key, default)

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, ToolRecord):
            other.unpack()
        return dict.__eq__(self.unpack(), other)

    def __ne__(self, other: Any) -> Any:
        equal = self.__eq__(other)
        return equal if equal is NotImplemented else not equal

    __hash__ = None  # type: ignore[assignment]

    def __or__(self, other: Any) -> Any:
        return dict(self) | other if isinstance(other, dict) else NotImplemented

    def __ror__(self, other: Any) -> Any:
        return other | dict(self) if isinstance(other, dict) else NotImplemented

    def __repr__(self) -> str:
        return dict.__repr__(self.unpack())

    def __copy__(self) -> Dict[str, Any]:
        return dict(self)

    def __deepcopy__(self, memo: Dict[int, Any]) -> "ToolRecord":
        # The packed bytes cannot change, so the copy shares them.
        made = memo[id(self)] = ToolRecord()
        for key, value in dict.items(self):
            if type(value) is not _Packed:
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


def snapshot(config: Dict[str, Any]) -> Dict[str, Any]:
    """A shallow copy of a config, which may be a plain dict, that unpacks nothing."""
    return config.snapshot() if isinstance(config, ToolRecord) else dict(config)


def pack_records(configs: List[Any]) -> List[Any]:
    """The same list of configs, each dict in it replaced by a packed record."""
    return [ToolRecord(c).pack() if type(c) is dict else c for c in configs]
