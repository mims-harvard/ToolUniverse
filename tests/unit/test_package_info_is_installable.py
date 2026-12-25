"""What `get_<package>_info` says about installing and licensing a package.

The conda command was made up from the package name, which searches the defaults
channel only: 117 of the 164 packages are not there, so the command fails for the
user (`conda install deeptools` -- it is on bioconda). The licence was whatever
PyPI's legacy `license` field held, which is empty since PEP 639 moved it to
`license_expression`, and for several projects is the whole licence text (scipy
55 KB, MDAnalysis 95 KB).
"""

import ast
import builtins
import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.package_tool import PackageTool

pytestmark = pytest.mark.unit

PACKAGES_DIR = (
    Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data" / "packages"
)


def _configs():
    for path in sorted(PACKAGES_DIR.glob("*.json")):
        for config in json.loads(path.read_text(encoding="utf-8")):
            yield path.name, config


def _answer(info, urls=None):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"info": info, "urls": urls or []}
    return response


def _run(config, info):
    with patch("tooluniverse.package_tool.requests.get", return_value=_answer(info)):
        return PackageTool(config).run({"include_examples": False})


# --- the shipped commands --------------------------------------------------
def test_every_package_carries_a_conda_command_with_its_channel():
    """A command without -c searches the defaults channel, where most are absent."""
    offenders = []
    for file_name, config in _configs():
        conda = ((config.get("local_info") or {}).get("installation") or {}).get(
            "conda"
        )
        if not conda:
            offenders.append(f"{file_name}::{config['name']}: no conda command")
        elif not conda.startswith("#") and not re.search(r"\s-c\s", conda):
            offenders.append(f"{file_name}::{config['name']}: {conda}")
    assert not offenders, "\n  ".join(["conda commands without a channel:"] + offenders)


def test_every_snippet_is_python_that_defines_the_names_it_uses():
    """A replaced call without its import is a NameError for whoever runs it."""
    offenders = []
    for file_name, config in _configs():
        snippet = (config.get("local_info") or {}).get("usage_example") or ""
        if "import *" in snippet:
            continue
        used, defined = {}, set(dir(builtins))
        for node in ast.walk(ast.parse(snippet)):
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    used.setdefault(node.id, node.lineno)
                else:
                    defined.add(node.id)
            elif isinstance(node, ast.alias):
                defined.add((node.asname or node.name).split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                defined.add(node.name)
            elif isinstance(node, ast.arg):
                defined.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                defined.add(node.name)
        missing = {name: line for name, line in used.items() if name not in defined}
        if missing:
            offenders.append(f"{file_name}::{config['name']}: {missing}")
    assert not offenders, "\n  ".join(["snippets with undefined names:"] + offenders)


def test_a_package_without_a_verified_command_says_so_instead_of_guessing():
    tool = PackageTool({"name": "get_x_info", "package_name": "x"})
    commands = tool._get_installation_instructions()
    assert commands["conda"].startswith("#")
    assert "pip install x" == commands["pip"]


def test_no_upgrade_command_is_offered_for_an_install_that_is_not_pip():
    config = {
        "name": "get_openchem_info",
        "package_name": "openchem",
        "local_info": {
            "installation": {
                "pip": "pip install git+https://github.com/Mariewelt/OpenChem.git",
                "conda": "# no conda package; use the pip command",
            }
        },
    }
    assert "pip_upgrade" not in PackageTool(config)._get_installation_instructions()


def test_the_verified_command_also_reaches_the_pypi_answer():
    """It used to be overwritten by `conda install <name>` on this path."""
    config = {
        "name": "get_deeptools_info",
        "package_name": "deeptools",
        "local_info": {
            "installation": {
                "conda": "conda install -c conda-forge -c bioconda deeptools"
            }
        },
    }
    result = _run(config, {"name": "deeptools", "version": "3.5.6"})
    assert result["installation"]["conda"].endswith("-c bioconda deeptools")


# --- what PyPI answers -----------------------------------------------------
def test_the_licence_comes_from_the_pep_639_field():
    info = {"license_expression": "BSD-3-Clause", "license": ""}
    assert _run({"name": "x", "package_name": "x"}, info)["license"] == "BSD-3-Clause"


def test_a_pasted_licence_text_is_answered_with_the_licence_name():
    info = {
        "license": "Copyright (c) 2001-2026 ...\n" + "x" * 50_000,
        "classifiers": ["License :: OSI Approved :: BSD License", "Topic :: Science"],
    }
    assert _run({"name": "x", "package_name": "x"}, info)["license"] == "BSD License"


def test_a_licence_text_without_a_name_is_cut_and_the_cut_is_named():
    info = {"license": "y" * 50_000}
    licence = _run({"name": "x", "package_name": "x"}, info)["license"]
    assert len(licence) < 400 and "cut here" in licence


def test_the_author_is_read_from_the_e_mail_field_when_that_is_all_there_is():
    info = {"author_email": "The Biopython Contributors <biopython@biopython.org>"}
    author = _run({"name": "x", "package_name": "x"}, info)["author"]
    assert author == "The Biopython Contributors"


def test_the_repository_is_found_whatever_the_key_is_called():
    info = {
        "project_urls": {
            "Homepage": "https://numba.pydata.org",
            "Source Code": "https://github.com/numba/numba",
        }
    }
    result = _run({"name": "x", "package_name": "x"}, info)
    assert result["repository"] == "https://github.com/numba/numba"


def test_the_curated_repository_is_used_when_pypi_names_none():
    config = {
        "name": "get_biotite_info",
        "package_name": "biotite",
        "local_info": {"repository": "https://github.com/biotite-dev/biotite"},
    }
    result = _run(config, {"project_urls": None})
    assert result["repository"] == "https://github.com/biotite-dev/biotite"


def test_a_failed_pypi_call_is_named_in_the_answer():
    """The reason used to be printed to stdout, where no caller sees it."""
    config = {
        "name": "get_biotite_info",
        "package_name": "biotite",
        "local_info": {"description": "A library for computational biology"},
    }
    failure = Exception("Failed to fetch from PyPI: 503")
    with patch("tooluniverse.package_tool.requests.get", side_effect=failure):
        result = PackageTool(config).run({"include_examples": False})
    assert result["source"] == "local"
    assert "503" in result["pypi_error"]


@pytest.mark.parametrize(
    "tool_name, import_name",
    [
        ("get_imbalanced_learn_info", "imblearn"),
        ("get_netcdf4_info", "netCDF4"),
        ("get_pillow_info", "PIL"),
        ("get_pyephem_info", "ephem"),
        ("get_chembl_webresource_client_info", "chembl_webresource_client"),
        ("get_scvi_tools_info", "scvi"),
        ("get_pyvcf_info", "vcf"),
        ("get_htmd_info", "htmd"),
    ],
)
def test_the_example_imports_the_module_not_the_distribution(tool_name, import_name):
    """`import scvi-tools` is not even Python; `import pillow` does not exist."""
    config = next(c for _, c in _configs() if c["name"] == tool_name)
    assert f"\nimport {import_name}\n" in PackageTool(config)._get_usage_example()


def test_htmd_is_not_the_website_generator_of_that_name_on_pypi():
    config = next(c for _, c in _configs() if c["name"] == "get_htmd_info")
    commands = PackageTool(config)._get_installation_instructions()
    assert commands["pip"] == "pip install acellera-htmd"
    assert commands["pip_upgrade"] == "pip install --upgrade acellera-htmd"
