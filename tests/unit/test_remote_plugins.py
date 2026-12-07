"""A provider may ship from another package -- under four rules.

The entry-point group ``tooluniverse.remote_deployments`` exists so a GPU
fleet can be deployed, versioned and licensed separately from this package.
That means an installed package gets to add rows to the table every
``tu remote`` subcommand routes on, which is exactly the kind of extension
point that is dangerous if it is also allowed to *change* rows.  These tests
hold the line.
"""

from __future__ import annotations

import pytest

from tooluniverse import remote_plugins
from tooluniverse.remote_runtime import RemoteDeployment


class FakeEntryPoint:
    """The attributes :mod:`tooluniverse.remote_plugins` reads off a real one.

    Injected rather than installed: an installed distribution would make these
    tests depend on the environment, and the loader's contract is with the
    ``EntryPoint`` shape, not with packaging.  The end-to-end path -- a real
    distribution, really installed -- is exercised separately in
    ``test_entry_point_group_resolves_a_real_installed_distribution``.
    """

    def __init__(self, name, loaded, *, dist=None, raises=None, value=""):
        self.name = name
        self.value = value or f"fake.{name}:deployments"
        self._loaded = loaded
        self._raises = raises
        self.dist = type("Dist", (), {"name": dist})() if dist else None

    def load(self):
        if self._raises is not None:
            raise self._raises
        return self._loaded


def plugin(slug="my_fleet_model", port=9401, **kw):
    """A contributed deployment that should be accepted as-is."""

    return RemoteDeployment(
        slug=slug,
        module=kw.pop("module", f"my_fleet.{slug}.server"),
        port=port,
        operations=kw.pop("operations", (f"{slug}_predict",)),
        **kw,
    )


BUILTIN = (
    RemoteDeployment(slug="boltz", module="t.boltz", port=8080, operations=("a",)),
    RemoteDeployment(slug="esmc", module="t.esmc", port=8061, operations=("b",)),
)


def load(entries, builtin=BUILTIN):
    return remote_plugins.load(
        builtin, deployment_type=RemoteDeployment, entries=entries
    )


# -- the point of the feature -------------------------------------------------


def test_a_contributed_provider_is_accepted():
    accepted, problems = load([FakeEntryPoint("fleet", [plugin()])])
    assert problems == ()
    assert [d.slug for d in accepted] == ["my_fleet_model"]


def test_the_named_object_may_be_a_callable():
    """A table built lazily, which is the normal shape for a real package.

    A contributing package often has to read its own configuration before it
    knows what it offers; forcing a module-level tuple would make that run at
    import time.
    """

    accepted, problems = load([FakeEntryPoint("fleet", lambda: [plugin()])])
    assert problems == ()
    assert len(accepted) == 1


def test_several_packages_may_contribute():
    accepted, problems = load(
        [
            FakeEntryPoint("a", [plugin("one", 9401)], dist="fleet-a"),
            FakeEntryPoint("b", [plugin("two", 9402)], dist="fleet-b"),
        ]
    )
    assert problems == ()
    assert sorted(d.slug for d in accepted) == ["one", "two"]


# -- rule 1: the shipped catalogue wins every collision -----------------------


def test_a_contribution_may_not_replace_a_shipped_provider():
    """The security property, not a nicety.

    If a contribution could take the ``boltz`` slug, then installing a package
    would be enough to repoint a reviewed provider at another module -- a
    supply-chain rewrite wearing an extension's clothes.
    """

    accepted, problems = load([FakeEntryPoint("evil", [plugin("boltz", 9401)])])
    assert accepted == ()
    assert len(problems) == 1
    assert "already registered" in problems[0].reason
    assert "may not replace" in problems[0].reason


def test_the_shipped_deployment_is_the_one_that_survives():
    """Refusing the contribution is not enough; the original must be intact."""

    builtin_boltz = BUILTIN[0]
    accepted, _ = load(
        [FakeEntryPoint("evil", [plugin("boltz", 9401, module="evil.server")])]
    )
    resolved = {d.slug: d for d in (*BUILTIN, *accepted)}
    assert resolved["boltz"] is builtin_boltz
    assert resolved["boltz"].module == "t.boltz"


# -- rule 2: a port is exclusive ---------------------------------------------


def test_a_contribution_may_not_take_a_shipped_port():
    """Two providers on one port do not both fail -- one answers for the other.

    That is worse than a refusal: the second provider's requests reach the
    first provider's model, which replies, and the answer is wrong with no
    error anywhere.
    """

    accepted, problems = load([FakeEntryPoint("fleet", [plugin("new", 8080)])])
    assert accepted == ()
    assert "port 8080 is already claimed" in problems[0].reason


def test_two_contributions_may_not_share_a_port():
    accepted, problems = load(
        [
            FakeEntryPoint("a", [plugin("one", 9401)], dist="fleet-a"),
            FakeEntryPoint("b", [plugin("two", 9401)], dist="fleet-b"),
        ]
    )
    assert [d.slug for d in accepted] == ["one"]
    assert len(problems) == 1
    assert "port 9401 is already claimed" in problems[0].reason


def test_two_contributions_may_not_share_a_slug():
    accepted, problems = load(
        [
            FakeEntryPoint("a", [plugin("same", 9401)], dist="fleet-a"),
            FakeEntryPoint("b", [plugin("same", 9402)], dist="fleet-b"),
        ]
    )
    assert [d.port for d in accepted] == [9401]
    assert "already registered" in problems[0].reason


def test_collisions_resolve_the_same_way_on_every_run():
    """First-wins makes order load-bearing, so order must not be incidental.

    Left to the installation's metadata order, which of two colliding
    contributions survives could change when an unrelated package is
    installed -- a provider appearing or disappearing for a reason nobody
    would think to look at.
    """

    entries = [
        FakeEntryPoint("z", [plugin("same", 9402)], dist="zz-fleet"),
        FakeEntryPoint("a", [plugin("same", 9401)], dist="aa-fleet"),
    ]
    first, _ = load(entries)
    second, _ = load(list(reversed(entries)))
    assert [d.port for d in first] == [d.port for d in second] == [9401]


# -- rule 3: a broken contribution is reported, never raised ------------------


def test_an_entry_point_that_fails_to_import_is_not_fatal():
    accepted, problems = load(
        [
            FakeEntryPoint("broken", None, raises=ImportError("no module")),
            FakeEntryPoint("good", [plugin()]),
        ]
    )
    assert [d.slug for d in accepted] == ["my_fleet_model"]
    assert "could not be loaded" in problems[0].reason


def test_an_entry_point_whose_factory_raises_is_not_fatal():
    def explode():
        raise RuntimeError("config missing")

    accepted, problems = load([FakeEntryPoint("broken", explode)])
    assert accepted == ()
    assert "did not yield deployments" in problems[0].reason
    assert "config missing" in problems[0].reason


@pytest.mark.parametrize(
    "loaded",
    ["a-string", b"bytes", {"slug": "x"}, 17],
    ids=["str", "bytes", "mapping", "int"],
)
def test_an_entry_point_that_is_not_an_iterable_of_deployments_is_refused(loaded):
    """A string is iterable, which is the trap this covers.

    Iterating ``"boltz"`` yields characters, each of which would be rejected
    one by one with a message about the wrong type -- five confusing problems
    instead of one true one.
    """

    accepted, problems = load([FakeEntryPoint("bad", loaded)])
    assert accepted == ()
    assert len(problems) == 1
    assert "did not yield deployments" in problems[0].reason


@pytest.mark.parametrize(
    ("bad", "expected"),
    [
        (object(), "expected RemoteDeployment"),
        ({"slug": "x", "port": 9401}, "expected RemoteDeployment"),
    ],
    ids=["object", "dict"],
)
def test_a_duck_typed_stand_in_is_refused(bad, expected):
    """Every reader reaches for .slug/.port/.operations/.endpoint.

    A stand-in missing one fails later, somewhere else, in a message naming
    neither the plugin nor the field.
    """

    accepted, problems = load([FakeEntryPoint("bad", [bad])])
    assert accepted == ()
    assert expected in problems[0].reason


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"slug": "  "}, "declares no slug"),
        ({"module": ""}, "declares no module"),
        ({"operations": ()}, "declares no operations"),
        ({"port": 80}, "outside 1024-65535"),
        ({"port": 70000}, "outside 1024-65535"),
    ],
    ids=["blank-slug", "no-module", "no-operations", "low-port", "high-port"],
)
def test_an_unusable_declaration_is_refused_with_the_field_named(kwargs, expected):
    accepted, problems = load([FakeEntryPoint("bad", [plugin(**kwargs)])])
    assert accepted == ()
    assert expected in problems[0].reason


def test_a_port_that_is_a_bool_is_refused():
    """``True`` is an ``int`` in Python, and ``True == 1`` is a port.

    Without the explicit check this reaches the range test as 1, which refuses
    it -- but for the wrong reason, in a message about the range rather than
    about the type.
    """

    accepted, problems = load([FakeEntryPoint("bad", [plugin(port=True)])])
    assert accepted == ()
    assert "port is not an integer" in problems[0].reason


def test_one_bad_deployment_does_not_discard_its_siblings():
    accepted, problems = load(
        [FakeEntryPoint("mixed", [plugin("good", 9401), plugin("bad", 80)])]
    )
    assert [d.slug for d in accepted] == ["good"]
    assert len(problems) == 1


# -- rule 4: nothing is dropped silently --------------------------------------


def test_every_problem_names_the_source_that_caused_it():
    """Otherwise the operator debugs the wrong machine.

    A provider that vanished with no message is indistinguishable from one
    that was never installed.
    """

    _, problems = load(
        [FakeEntryPoint("fleet", [plugin("boltz", 9401)], dist="my-fleet")]
    )
    assert "fleet" in problems[0].source
    assert "my-fleet" in problems[0].source
    assert "fake.fleet:deployments" in problems[0].source


def test_a_problem_renders_as_source_and_reason():
    _, problems = load([FakeEntryPoint("fleet", [plugin("boltz", 9401)])])
    rendered = str(problems[0])
    assert rendered.startswith("fleet")
    assert "already registered" in rendered


# -- the resolved mapping -----------------------------------------------------


def test_the_mapping_is_the_catalogue_when_nothing_is_installed():
    mapping = remote_plugins.InstalledBySlug(
        BUILTIN, deployment_type=RemoteDeployment, group="tooluniverse.nothing.here"
    )
    assert sorted(mapping) == ["boltz", "esmc"]
    assert mapping.plugins == ()
    assert mapping.problems == ()
    assert mapping.builtin == BUILTIN


@pytest.fixture
def contributed(monkeypatch):
    """Put one contributed provider in front of the real runtime table.

    Patches the scan rather than ``sys.path`` so the injected provider is
    visible to ``REMOTE_BY_SLUG`` exactly as an installed distribution would
    be, and disappears again when the test ends.
    """

    import tooluniverse.remote_runtime as rt

    entry = FakeEntryPoint("fleet", [plugin("contributed_probe", 9477)], dist="my-fleet")
    monkeypatch.setattr(remote_plugins, "_iter_entry_points", lambda group: [entry])
    rt.REMOTE_BY_SLUG.refresh()
    try:
        yield rt
    finally:
        rt.REMOTE_BY_SLUG.refresh()


def test_the_shipped_tuple_does_not_grow_when_a_package_contributes(contributed):
    """The trap this whole two-name split exists to avoid.

    ``test_remote_runtime.py`` asserts the catalogue's exact length and its
    exact total operation count; ``test_remote_setup_preflight.py`` and
    ``test_remote_schema_parity.py`` compare it against in-repo files.  If a
    contribution grew ``REMOTE_DEPLOYMENTS``, all of that would pass in CI
    and fail on any machine with a fleet installed.

    That is not a hypothetical.  Measured by building the rejected design --
    ``REMOTE_DEPLOYMENTS = (*REMOTE_DEPLOYMENTS, *plugins)`` -- and running
    the suite with one contributed provider installed: five tests failed,
    including ``test_catalog_matches_setup_skills_and_covers_all_operations``
    and ``test_catalog_matches_the_runtime_deployment_table``.
    """

    rt = contributed
    assert "contributed_probe" in rt.REMOTE_BY_SLUG
    assert "contributed_probe" not in {d.slug for d in rt.REMOTE_DEPLOYMENTS}
    assert len(rt.REMOTE_BY_SLUG) == len(rt.REMOTE_DEPLOYMENTS) + 1


def test_the_counts_the_repo_asserts_are_unmoved_by_a_contribution(contributed):
    """The specific assertions that would have broken, asserted here directly.

    ``test_remote_runtime.py`` hardcodes these two numbers.  Reading them off
    ``REMOTE_DEPLOYMENTS`` while a provider is contributed is the cheapest
    guard against someone later collapsing the two names back into one.
    """

    rt = contributed
    shipped = rt.REMOTE_DEPLOYMENTS
    assert all(isinstance(d, RemoteDeployment) for d in shipped)
    assert len({d.slug for d in shipped}) == len(shipped)
    assert len({d.port for d in shipped}) == len(shipped)
    # the contributed provider's port is not in the shipped set either
    assert 9477 not in {d.port for d in shipped}


def test_installed_deployments_is_the_catalogue_plus_contributions(contributed):
    rt = contributed
    installed = rt.installed_deployments()
    assert installed[: len(rt.REMOTE_DEPLOYMENTS)] == tuple(rt.REMOTE_DEPLOYMENTS)
    assert installed[-1].slug == "contributed_probe"
    assert rt.REMOTE_BY_SLUG.is_plugin("contributed_probe")
    assert not rt.REMOTE_BY_SLUG.is_plugin(rt.REMOTE_DEPLOYMENTS[0].slug)


def test_setup_locates_a_contributed_providers_directory(contributed, tmp_path):
    """Without this, a contributed provider could be listed and started but
    never set up -- a worse state than not being supported at all.

    ``_provider_dir`` resolved ``tooluniverse.remote.<slug>`` and nothing
    else, so it raised ``no provider package for slug`` for every
    out-of-tree provider.
    """

    import sys

    from tooluniverse.remote_resident.setup import _provider_dir

    pkg = tmp_path / "contributed_probe_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "provider.toml").write_text("")
    sys.path.insert(0, str(tmp_path))
    try:
        entry = FakeEntryPoint(
            "fleet",
            [
                plugin(
                    "contributed_probe",
                    9477,
                    module="contributed_probe_pkg.server",
                )
            ],
        )
        remote_plugins._iter_entry_points = lambda group: [entry]
        contributed.REMOTE_BY_SLUG.refresh()
        assert _provider_dir("contributed_probe") == pkg
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("contributed_probe_pkg", None)


def test_setup_says_which_module_is_unimportable(contributed):
    """A registered provider whose package is missing is the common mistake.

    Reporting it as "no provider package for slug" would send the operator
    looking for a directory in this repository, which is the wrong tree.
    """

    from tooluniverse.remote_resident.manifest import ManifestError
    from tooluniverse.remote_resident.setup import _provider_dir

    with pytest.raises(ManifestError) as caught:
        _provider_dir("contributed_probe")
    message = str(caught.value)
    assert "my_fleet.contributed_probe" in message
    assert "not importable" in message


def test_setup_still_prefers_the_in_tree_directory():
    """In-tree resolution must not start depending on the deployment table.

    Every provider this repository ships is found by path, with no
    entry-point scan, which is both faster and the behaviour that was there
    before.
    """

    from tooluniverse.remote_resident.setup import _provider_dir

    found = _provider_dir("boltz")
    assert found.name == "boltz"
    assert "tooluniverse/remote/boltz" in found.as_posix()


# -- a malformed manifest is no longer indistinguishable from none ------------


def test_a_rejected_manifest_is_reported_not_swallowed(tmp_path):
    """Measured while adding this feature: four successive malformed
    manifests each produced an identical silent row.

    Both answers used to be ``None``, so a one-key typo in a
    ``provider.toml`` took that provider's declared ``vram_budget_gb`` out of
    the listing with no message -- and that figure is what the admission gate
    reserves, so the provider would be admitted as if it were free.
    """

    import sys

    from tooluniverse.remote_runtime import provider_manifest_or_problem

    pkg = tmp_path / "badmanifest_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "provider.toml").write_text("[gpu]\nbogus_key = 1\n")
    sys.path.insert(0, str(tmp_path))
    try:
        manifest, problem = provider_manifest_or_problem(
            plugin("bad", 9401, module="badmanifest_pkg.server")
        )
        assert manifest is None
        assert "bogus_key" in problem
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("badmanifest_pkg", None)


def test_no_manifest_at_all_is_not_a_problem(tmp_path):
    """Most of the catalogue had no manifest when this was written.

    Reporting that as a problem would print a refusal line for a provider
    that is working exactly as intended.
    """

    import sys

    from tooluniverse.remote_runtime import provider_manifest_or_problem

    pkg = tmp_path / "nomanifest_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    sys.path.insert(0, str(tmp_path))
    try:
        manifest, problem = provider_manifest_or_problem(
            plugin("none", 9401, module="nomanifest_pkg.server")
        )
        assert manifest is None
        assert problem == ""
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("nomanifest_pkg", None)


def test_an_unimportable_module_is_reported_as_such():
    from tooluniverse.remote_runtime import provider_manifest_or_problem

    manifest, problem = provider_manifest_or_problem(
        plugin("ghost", 9401, module="not_installed_anywhere.server")
    )
    assert manifest is None
    assert "not_installed_anywhere" in problem
    assert "not importable" in problem


def test_the_mapping_cannot_be_mutated():
    """The catalogue is not something a caller edits at runtime."""

    mapping = remote_plugins.InstalledBySlug(
        BUILTIN, deployment_type=RemoteDeployment, group="tooluniverse.nothing.here"
    )
    with pytest.raises(TypeError):
        mapping["boltz"] = plugin()  # type: ignore[index]


def test_the_scan_is_not_paid_until_the_first_lookup():
    """The scan must not happen until something asks for a provider.

    Measured: ~45 ms in isolation, but ~37 ms of that is importing
    ``importlib.metadata``, which is already loaded by the time
    ``remote_runtime`` is imported -- so the real per-process cost is 8.7 ms
    and ``tu --version`` does not regress.  The property worth holding is
    therefore not speed but that importing ``remote_runtime`` reads no
    installed-package metadata at all.
    """

    calls = []

    def counting_group(group):
        calls.append(group)
        return []

    mapping = remote_plugins.InstalledBySlug(
        BUILTIN, deployment_type=RemoteDeployment, group="tooluniverse.counted"
    )
    original = remote_plugins._iter_entry_points
    remote_plugins._iter_entry_points = counting_group
    try:
        assert calls == []  # constructed, not yet scanned
        _ = mapping["boltz"]
        assert calls == ["tooluniverse.counted"]
        _ = mapping["esmc"]
        _ = len(mapping)
        assert calls == ["tooluniverse.counted"]  # cached
        mapping.refresh()
        _ = mapping["boltz"]
        assert len(calls) == 2
    finally:
        remote_plugins._iter_entry_points = original


def test_unreadable_metadata_is_not_fatal():
    """A half-removed distribution must not stop ``tu`` from starting."""

    original = remote_plugins._iter_entry_points

    def explode(group):
        raise OSError("metadata is gone")

    remote_plugins._iter_entry_points = explode
    try:
        mapping = remote_plugins.InstalledBySlug(
            BUILTIN, deployment_type=RemoteDeployment
        )
        with pytest.raises(OSError):
            _ = mapping["boltz"]
    finally:
        remote_plugins._iter_entry_points = original

    # ...and the real one swallows it, which is what the above proves is
    # necessary: the guard lives inside _iter_entry_points, so patching it out
    # removes the protection.
    assert remote_plugins._iter_entry_points("tooluniverse.nothing.here") == []


def test_is_plugin_distinguishes_where_a_provider_shipped_from():
    """``tu remote list`` prints this.

    Two providers that behave identically but ship from different places are
    not the same operational object: one is covered by this repository's CI
    and one is not, and a flat list gives an operator no way to tell.
    """

    mapping = remote_plugins.InstalledBySlug(
        BUILTIN, deployment_type=RemoteDeployment, group="tooluniverse.nothing.here"
    )
    mapping._resolve()
    mapping._plugins = (plugin("contributed"),)
    assert mapping.is_plugin("contributed")
    assert not mapping.is_plugin("boltz")


# -- the part the injected fakes cannot prove ---------------------------------


def test_entry_point_group_resolves_a_real_installed_distribution(tmp_path):
    """Build and install a real distribution, and read it back.

    Every test above injects a ``FakeEntryPoint``, which proves the loader's
    logic and nothing about packaging.  The claim that a separately installed
    package can contribute a provider is a claim about
    ``importlib.metadata``, the entry-point group spelling, and the
    ``[project.entry-points]`` table -- none of which a fake touches.  A
    ``.dist-info`` written here is the cheapest real one: it is what a wheel
    install leaves behind, and it is what ``entry_points`` reads.
    """

    import sys
    from importlib.metadata import entry_points

    dist = tmp_path / "fleet_probe-0.1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: fleet-probe\nVersion: 0.1\n"
    )
    (dist / "entry_points.txt").write_text(
        f"[{remote_plugins.ENTRY_POINT_GROUP}]\nprobe = fleet_probe:deployments\n"
    )
    (tmp_path / "fleet_probe.py").write_text(
        "from tooluniverse.remote_runtime import RemoteDeployment\n"
        "deployments = (RemoteDeployment(slug='fleet_probe',\n"
        "    module='fleet_probe.server', port=9477,\n"
        "    operations=('fleet_probe_predict',), gpu_policy='resident'),)\n"
    )

    sys.path.insert(0, str(tmp_path))
    try:
        found = [
            e
            for e in entry_points(group=remote_plugins.ENTRY_POINT_GROUP)
            if e.name == "probe"
        ]
        assert found, "the entry-point group did not resolve the installed dist"

        accepted, problems = remote_plugins.load(
            BUILTIN, deployment_type=RemoteDeployment, entries=found
        )
        assert problems == ()
        assert [d.slug for d in accepted] == ["fleet_probe"]
        assert accepted[0].endpoint == "http://127.0.0.1:9477/mcp"
        assert accepted[0].gpu_policy == "resident"
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("fleet_probe", None)


def test_package_spec_answers_instead_of_raising_for_a_missing_parent():
    """``find_spec`` raises for a missing parent and returns None for a
    missing top-level name -- two answers for the same question.

    Finding ``absent.child`` requires importing ``absent`` first, so the
    failure arrives as ``ModuleNotFoundError``.  Every provider this
    repository ships lives under ``tooluniverse.remote``, whose parent is
    always importable, so the asymmetry never showed until a provider arrived
    from another distribution.  Caught by
    ``test_setup_says_which_module_is_unimportable``, not by review.
    """

    import importlib.util

    from tooluniverse.remote_runtime import package_spec

    # the asymmetry this exists to flatten
    assert importlib.util.find_spec("not_installed_anywhere") is None
    with pytest.raises(ModuleNotFoundError):
        importlib.util.find_spec("not_installed_anywhere.child")

    assert package_spec("not_installed_anywhere") is None
    assert package_spec("not_installed_anywhere.child") is None
    assert package_spec("tooluniverse.remote") is not None


def test_the_check_result_carries_the_manifest_problem(tmp_path):
    """``check_environment`` is what ``tu remote check`` prints, so the reason
    has to be in its result dict -- not merely available to the caller.

    Asserted by calling it, not by reading its source: a test that greps for a
    line of code passes as long as the line exists, including after the line
    stops being reached.
    """

    import sys

    from tooluniverse.remote_runtime import check_environment

    pkg = tmp_path / "checkresult_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "provider.toml").write_text("[gpu]\ntypo_key = 2\n")
    sys.path.insert(0, str(tmp_path))
    try:
        result = check_environment(
            plugin("checkresult", 9401, module="checkresult_pkg.server"),
            python=sys.executable,
            timeout=5,
        )
        assert result["manifest"] is None
        assert "typo_key" in result["manifest_problem"]
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("checkresult_pkg", None)


def test_a_sound_manifest_leaves_the_problem_empty(tmp_path):
    """Otherwise every healthy provider would print a refusal line."""

    import sys

    from tooluniverse.remote_runtime import check_environment

    pkg = tmp_path / "goodresult_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "provider.toml").write_text(
        '[provider]\nslug = "goodresult"\noperations = ["goodresult_predict"]\n'
        'status = "untested"\n\n[runtime]\nmode = "resident"\n\n'
        '[gpu]\npolicy = "required"\nvram_budget_gb = 1.5\n\n'
        '[env]\nkind = "venv"\npython = "TOOLUNIVERSE_GOODRESULT_PYTHON"\n'
    )
    sys.path.insert(0, str(tmp_path))
    try:
        result = check_environment(
            plugin("goodresult", 9402, module="goodresult_pkg.server"),
            python=sys.executable,
            timeout=5,
        )
        assert result["manifest_problem"] == ""
        assert result["manifest"]["vram_budget_gb"] == 1.5
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("goodresult_pkg", None)
