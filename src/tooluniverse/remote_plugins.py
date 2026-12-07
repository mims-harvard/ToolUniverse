"""Provider entry points contributed by other installed packages.

``REMOTE_DEPLOYMENTS`` in :mod:`tooluniverse.remote_runtime` is the catalogue
*this repository ships*: a frozen tuple, reviewed, and policed by tests that
assert its exact size.  It is deliberately not the list of providers an
installation can run.  A GPU fleet is deployed, versioned and tested on a
different cadence from this package -- and some of it cannot be published at
all, because model weights carry licences that forbid redistribution -- so a
provider has to be able to live in another distribution entirely.

This module is how one does.  A package declares the entry-point group
``tooluniverse.remote_deployments``::

    [project.entry-points."tooluniverse.remote_deployments"]
    my_fleet = "my_fleet.providers:deployments"

and the named object is either an iterable of ``RemoteDeployment`` or a
zero-argument callable returning one.  Nothing else about the contributing
package is assumed: its providers' ``provider.toml`` files are already found
without help, because :func:`tooluniverse.remote_runtime.provider_manifest`
resolves a manifest from the deployment's **own module package** rather than
from ``tooluniverse.remote``.

Four rules, each enforced here and tested:

**The shipped catalogue wins every collision.**  A contributed deployment that
reuses a registered slug is refused, not applied.  Were it allowed, installing
a package would be enough to silently repoint ``boltz`` at another module or
another port -- a supply-chain rewrite of a reviewed entry point, disguised as
an extension.

**A port is exclusive.**  Two providers on one port do not both fail; the
second one's traffic reaches the first one's model, which answers it.  So a
contributed deployment is refused if its port is already claimed, by the
catalogue or by a contribution accepted before it.

**A broken contribution is reported, never raised.**  An entry point whose
import fails, or returns the wrong type, or describes an unusable provider,
must not take down ``tu``.  It is skipped and recorded in
:func:`problems`, which ``tu remote list`` prints.

**Dropping something silently is not an option.**  Every refusal carries the
source that caused it and the reason, because a provider that vanishes with no
message is indistinguishable from one that was never installed, and an
operator would debug the wrong machine.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

ENTRY_POINT_GROUP = "tooluniverse.remote_deployments"

# A port this low is almost certainly a mistake rather than a choice, and a
# provider bound there would need privileges the pool does not have.
_MIN_PORT = 1024
_MAX_PORT = 65535


@dataclass(frozen=True)
class PluginProblem:
    """One contribution that was refused, and why.

    ``source`` names the entry point as the installed metadata spells it, so
    the message points at the distribution to fix rather than at this file.
    """

    source: str
    reason: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.source}: {self.reason}"


def _describe(entry: Any) -> str:
    name = getattr(entry, "name", None) or "<unnamed>"
    value = getattr(entry, "value", None)
    dist = getattr(getattr(entry, "dist", None), "name", None)
    parts = [str(name)]
    if value:
        parts.append(f"= {value}")
    if dist:
        parts.append(f"(from {dist})")
    return " ".join(parts)


def _entry_sort_key(entry: Any) -> tuple[str, str]:
    """Order contributions deterministically.

    Collisions are resolved first-wins, so the *order* decides which of two
    colliding contributions is kept.  Left to the installation's metadata
    order, that answer could change when an unrelated package is installed,
    making a provider appear or disappear for a reason nobody would look for.
    """

    dist = getattr(getattr(entry, "dist", None), "name", "") or ""
    return (str(dist), str(getattr(entry, "name", "") or ""))


def _iter_entry_points(group: str) -> list[Any]:
    """The installed entry points in ``group``, or none if they cannot be read.

    Metadata on disk is not guaranteed readable or well formed -- a partially
    removed distribution is enough -- and this must not be the thing that
    stops ``tu`` from starting.
    """

    try:
        from importlib.metadata import entry_points
    except Exception:  # pragma: no cover - importlib.metadata is stdlib
        return []
    try:
        return list(entry_points(group=group))
    except Exception:
        return []


def _unpack(loaded: Any) -> Iterable[Any]:
    """What the entry point named, resolved to an iterable of deployments.

    A callable is called with no arguments: that is what lets a contributing
    package build its table lazily, which matters because the alternative is a
    module-level tuple evaluated at import time in a package that may need to
    read its own configuration first.
    """

    if callable(loaded):
        loaded = loaded()
    if isinstance(loaded, (str, bytes)) or isinstance(loaded, Mapping):
        raise TypeError(
            f"expected an iterable of deployments, got {type(loaded).__name__}"
        )
    return loaded


def _reject(deployment: Any, *, deployment_type: type) -> str | None:
    """Why this object cannot serve as a deployment, or ``None`` if it can.

    The type check is not pedantry: every reader of the table reaches for
    ``.slug``, ``.port``, ``.operations`` and ``.endpoint``, and a duck-typed
    stand-in that is missing one fails later, somewhere else, in a message that
    names neither the plugin nor the field.
    """

    if not isinstance(deployment, deployment_type):
        return (
            f"expected {deployment_type.__name__}, "
            f"got {type(deployment).__name__}"
        )
    slug = getattr(deployment, "slug", "")
    if not isinstance(slug, str) or not slug.strip():
        return "declares no slug"
    module = getattr(deployment, "module", "")
    if not isinstance(module, str) or not module.strip():
        return f"{slug}: declares no module to run"
    port = getattr(deployment, "port", None)
    if not isinstance(port, int) or isinstance(port, bool):
        return f"{slug}: port is not an integer"
    if not _MIN_PORT <= port <= _MAX_PORT:
        return f"{slug}: port {port} is outside {_MIN_PORT}-{_MAX_PORT}"
    operations = getattr(deployment, "operations", ())
    if not operations:
        return f"{slug}: declares no operations, so it would expose nothing"
    return None


def load(
    builtin: Iterable[Any],
    *,
    deployment_type: type,
    entries: Iterable[Any] | None = None,
    group: str = ENTRY_POINT_GROUP,
) -> tuple[tuple[Any, ...], tuple[PluginProblem, ...]]:
    """Resolve contributed deployments against the shipped catalogue.

    Returns ``(accepted, problems)``.  ``builtin`` is never consulted for
    anything but collisions, and is never modified or returned: the caller
    concatenates, so the shipped tuple stays exactly what the repository
    shipped.
    """

    taken_slugs = {d.slug for d in builtin}
    taken_ports = {d.port for d in builtin}
    accepted: list[Any] = []
    problems: list[PluginProblem] = []

    if entries is None:
        entries = _iter_entry_points(group)

    for entry in sorted(entries, key=_entry_sort_key):
        source = _describe(entry)
        try:
            loaded = entry.load()
        except Exception as exc:  # noqa: BLE001 - a bad plugin must not be fatal
            problems.append(
                PluginProblem(source, f"could not be loaded: {exc!r}")
            )
            continue
        try:
            candidates = list(_unpack(loaded))
        except Exception as exc:  # noqa: BLE001 - same reason
            problems.append(
                PluginProblem(source, f"did not yield deployments: {exc!r}")
            )
            continue

        for candidate in candidates:
            reason = _reject(candidate, deployment_type=deployment_type)
            if reason is not None:
                problems.append(PluginProblem(source, reason))
                continue
            if candidate.slug in taken_slugs:
                problems.append(
                    PluginProblem(
                        source,
                        f"{candidate.slug!r} is already registered; "
                        "a contributed provider may not replace one",
                    )
                )
                continue
            if candidate.port in taken_ports:
                problems.append(
                    PluginProblem(
                        source,
                        f"{candidate.slug}: port {candidate.port} is already "
                        "claimed, and two providers on one port answer each "
                        "other's requests",
                    )
                )
                continue
            taken_slugs.add(candidate.slug)
            taken_ports.add(candidate.port)
            accepted.append(candidate)

    return tuple(accepted), tuple(problems)


class InstalledBySlug(Mapping):
    """``slug -> deployment`` over the catalogue plus what is installed.

    A lazy ``Mapping`` rather than a dict built at import time.  The scan
    happens on the first lookup and is cached for the process.

    Measured, because the first figure was misleading: in isolation the scan
    costs ~45 ms, but ~37 ms of that is importing ``importlib.metadata``,
    which is already in ``sys.modules`` by the time this module is imported.
    The real per-process cost is **8.7 ms**, and ``tu --version`` shows no
    regression against ``main`` (1.46-1.50 s versus 1.54-1.58 s, three runs
    each).  So laziness is not buying a visible startup win here; it is
    buying that ``import tooluniverse.remote_runtime`` has no side effect on
    the installed-package metadata, which is the part worth keeping.

    It is a ``Mapping``, not a dict subclass, so that it cannot be mutated:
    the shipped catalogue is not something a caller gets to edit at runtime.
    """

    def __init__(
        self,
        builtin: Iterable[Any],
        *,
        deployment_type: type,
        group: str = ENTRY_POINT_GROUP,
    ) -> None:
        self._builtin = tuple(builtin)
        self._deployment_type = deployment_type
        self._group = group
        self._resolved: dict[str, Any] | None = None
        self._plugins: tuple[Any, ...] = ()
        self._problems: tuple[PluginProblem, ...] = ()

    def _resolve(self) -> dict[str, Any]:
        if self._resolved is None:
            self._plugins, self._problems = load(
                self._builtin,
                deployment_type=self._deployment_type,
                group=self._group,
            )
            self._resolved = {
                d.slug: d for d in (*self._builtin, *self._plugins)
            }
        return self._resolved

    # -- Mapping ---------------------------------------------------------
    def __getitem__(self, slug: str) -> Any:
        return self._resolve()[slug]

    def __iter__(self) -> Iterator[str]:
        return iter(self._resolve())

    def __len__(self) -> int:
        return len(self._resolve())

    # -- extras ----------------------------------------------------------
    @property
    def builtin(self) -> tuple[Any, ...]:
        """The shipped catalogue, untouched by any contribution."""

        return self._builtin

    @property
    def plugins(self) -> tuple[Any, ...]:
        """Contributions accepted from other installed packages."""

        self._resolve()
        return self._plugins

    @property
    def problems(self) -> tuple[PluginProblem, ...]:
        """Contributions refused, each with the source and the reason."""

        self._resolve()
        return self._problems

    def is_plugin(self, slug: str) -> bool:
        """Whether ``slug`` came from another package rather than this one.

        ``tu remote list`` prints this.  Two providers that behave identically
        but ship from different places are not the same operational object --
        one is covered by this repository's CI and one is not -- and an
        operator reading a flat list has no way to tell.
        """

        self._resolve()
        return any(d.slug == slug for d in self._plugins)

    def refresh(self) -> None:
        """Drop the cache so the next lookup scans again.

        For tests, and for a long-lived process that installs a provider
        package while running.
        """

        self._resolved = None
        self._plugins = ()
        self._problems = ()


__all__ = [
    "ENTRY_POINT_GROUP",
    "InstalledBySlug",
    "PluginProblem",
    "load",
]
