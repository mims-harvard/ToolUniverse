"""PDBePISA retired its CGI/XML backend; the tools drive the JSON API instead.

The legacy ``/pdbe/pisa/cgi-bin/interfaces.pisa`` and ``multimers.pisa`` URLs
now serve the HTML single-page app, so every call died with
"Failed to parse XML: syntax error: line 1, column 0". The service moved to the
FastAPI/JSON backend at ``/pdbe/pdbe-kb/pisa/api/``, driven by submitting the
entry's mmCIF and polling the job to completion. These tests pin the new flow
so the dead CGI paths cannot silently return.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

import tooluniverse.pdbepisa_tool as pisa
from tooluniverse.pdbepisa_tool import PDBePISATool

pytestmark = pytest.mark.unit

SRC = Path(pisa.__file__).read_text()


def test_retired_cgi_endpoints_are_gone_from_the_source():
    # Match the URL form, not the host: www.ebi.ac.uk is still the new API's
    # host, so only the retired CGI paths must be absent.
    assert "cgi-bin" not in SRC
    assert "interfaces.pisa" not in SRC
    assert "multimers.pisa" not in SRC
    assert "pdbe-kb/pisa/api" in SRC


class _Resp:
    def __init__(self, payload=None, status_code=200, content=b""):
        self._payload = payload
        self.status_code = status_code
        self.content = content
        self.text = ""

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"HTTP {self.status_code}")


def _tool(operation):
    return PDBePISATool(
        {"name": f"PDBePISA_{operation}", "fields": {"operation": operation}}
    )


def _fake_session(results_payload):
    """A session that serves a coord file, a cached submit, a finished job,
    then the given results payload for any results GET."""
    session = MagicMock()

    def fake_get(url, timeout=None, **kwargs):
        if url.endswith(".cif"):
            return _Resp(status_code=200, content=b"data_FAKE\n")
        if "/job-status/" in url:
            return _Resp({"status_code": 0, "message": "Job finished successfully"})
        if "/ancillary/" in url:
            ids = [{"interface_id": row["interface_id"]} for row in results_payload]
            return _Resp({"interfaces": ids})
        return _Resp(results_payload)

    def fake_post(url, files=None, timeout=None, **kwargs):
        # 208 = already computed (cached), the common repeat-call path.
        return _Resp({"job_id": "a" * 32}, status_code=208)

    session.get.side_effect = fake_get
    session.post.side_effect = fake_post
    return session


def test_get_interfaces_parses_the_json_interface_table():
    rows = [
        {
            "int_type": 1,
            "interface_id": 1,
            "auth_asym_id_1": "A",
            "int_natoms_1": 58,
            "int_nres_1": 18,
            "auth_asym_id_2": "B",
            "int_natoms_2": 48,
            "int_nres_2": 13,
            "int_area": 498.3,
            "int_solv_energy": -3.1,
            "pvalue": 0.215,
            "css": 0.5,
            "complex_keys_with_interface": [0],
            "n_h_bonds": 6,
            "n_salt_bridges": 2,
            "n_ss_bonds": 0,
        }
    ]
    tool = _tool("get_interfaces")
    tool.session = _fake_session(rows)
    result = tool.run({"pdb_id": "4HHB"})

    assert result["status"] == "success"
    data = result["data"]
    assert data["pdb_code"] == "4hhb"
    assert data["n_interfaces"] == 1
    iface = data["interfaces"][0]
    assert iface["id"] == 1
    assert iface["interface_area"] == 498.3
    assert iface["p_value"] == 0.215
    assert iface["css_score"] == 0.5
    assert iface["n_h_bonds"] == 6
    assert [m["chain_id"] for m in iface["molecules"]] == ["A", "B"]
    assert iface["molecules"][0]["interface_residues"] == 18


def test_get_assemblies_parses_the_json_complex_table():
    rows = [
        {
            "complex_key": 0,
            "pisa_analysis_type": "Asymmetric unit",
            "formula": "A(2)B(2)",
            "composition": "ACBD",
            "asa": 24006.1,
            "bsa": 11640.2,
            "int_energy": -97.8,
            "diss_energy": 5.972,
            "entropy": 36.8,
            "mmsize": 4,
            "n_uc": 0,
            "symmetry_number": 2,
            "n_interfaces": 13,
        }
    ]
    tool = _tool("get_assemblies")
    tool.session = _fake_session(rows)
    result = tool.run({"pdb_id": "4hhb"})

    assert result["status"] == "success"
    asm = result["data"]["assemblies"][0]
    assert result["data"]["total_assemblies"] == 1
    assert asm["formula"] == "A(2)B(2)"
    assert asm["dissociation_energy"] == 5.972
    assert asm["macromolecular_size"] == 4
    assert asm["symmetry_number"] == 2


def test_get_monomer_analysis_aggregates_per_chain():
    rows = [
        {
            "interface_id": 1,
            "auth_asym_id_1": "A",
            "int_nres_1": 18,
            "auth_asym_id_2": "B",
            "int_nres_2": 13,
            "int_area": 500.0,
            "int_solv_energy": -3.1,
        },
        {
            "interface_id": 2,
            "auth_asym_id_1": "A",
            "int_nres_1": 5,
            "auth_asym_id_2": "A",
            "int_nres_2": 6,
            "int_area": 100.0,
            "int_solv_energy": -0.5,
        },
    ]
    tool = _tool("get_monomer_analysis")
    tool.session = _fake_session(rows)
    result = tool.run({"pdb_id": "4hhb"})

    assert result["status"] == "success"
    chains = {c["chain_id"]: c for c in result["data"]["chains"]}
    # Chain A participates in interface 1 once and interface 2 twice (both sides).
    assert chains["A"]["interface_count"] == 3
    assert chains["A"]["total_interface_area"] == pytest.approx(700.0)
    assert chains["B"]["interface_count"] == 1


def test_bad_pdb_id_is_rejected_before_submission():
    tool = _tool("get_interfaces")
    tool.session = _fake_session([])
    result = tool.run({"pdb_id": "../etc"})
    assert result["status"] == "error"
    assert "Invalid PDB id" in result["error"]


def _haem_rows():
    base = {"auth_asym_id_1": "A", "auth_asym_id_2": "A", "int_nres_1": 1}
    table = [
        {**base, "interface_id": 5, "int_area": 614.6, "int_nres_2": 26},
        {**base, "interface_id": 9, "int_area": 200.0, "int_nres_2": 7},
    ]
    ancillary = {
        "interfaces": [
            {
                "interface_id": 5,
                "ccd_id_1": "HEM",
                "auth_seq_id_start_1": 142,
                "symmetry_operation": "X,Y,Z",
            },
            # PISA's own flag is false on contacts with a symmetry copy.
            {
                "interface_id": 9,
                "symmetry_operation": "X,Y,Z-1",
                "crystallographic_contact": False,
            },
        ]
    }
    return table, ancillary


def _session_with_ancillary():
    table, ancillary = _haem_rows()
    session = _fake_session(table)
    plain = session.get.side_effect
    session.get.side_effect = lambda url, **kw: (
        _Resp(ancillary) if "/ancillary/" in url else plain(url, **kw)
    )
    return session


def test_a_haem_is_not_reported_as_the_chain_it_sits_in():
    tool = _tool("get_interfaces")
    tool.session = _session_with_ancillary()
    haem, contact = tool.run({"pdb_id": "4hhb"})["data"]["interfaces"]
    assert haem["molecules"][0]["ligand"] == "HEM"
    assert haem["molecules"][0]["ligand_residue"] == 142
    assert haem["molecules"][1]["ligand"] is None
    assert contact["symmetry_copy"] is True
    assert haem["symmetry_copy"] is False


def test_ligand_area_is_not_added_to_the_chain_twice():
    tool = _tool("get_monomer_analysis")
    tool.session = _session_with_ancillary()
    data = tool.run({"pdb_id": "4hhb"})["data"]
    (chain,) = data["chains"]
    # Haem contact once, crystal contact on both sides.
    assert chain["total_interface_area"] == pytest.approx(1014.6)
    assert chain["symmetry_copy_area"] == pytest.approx(400.0)
    assert [lig["component_id"] for lig in data["ligands"]] == ["[HEM]A:142"]


@pytest.mark.parametrize("operation", ["get_interfaces", "get_monomer_analysis"])
@pytest.mark.parametrize(
    "ancillary", [_Resp(None, status_code=500), _Resp({"interfaces": []})]
)
def test_unknown_ligands_are_an_error_not_chains(operation, ancillary):
    tool = _tool(operation)
    session = _session_with_ancillary()
    plain = session.get.side_effect
    session.get.side_effect = lambda url, **kw: (
        ancillary if "/ancillary/" in url else plain(url, **kw)
    )
    tool.session = session
    assert tool.run({"pdb_id": "4hhb"})["status"] == "error"


def test_slow_first_archive_falls_back_to_the_second():
    tool = _tool("get_interfaces")
    session = _fake_session([])
    plain, asked = session.get.side_effect, []

    def get(url, **kw):
        asked.append(url)
        if len(asked) == 1:
            raise pisa.requests.exceptions.ConnectTimeout("slow")
        return plain(url, **kw)

    session.get.side_effect = get
    tool.session = session
    assert tool.run({"pdb_id": "4hhb"})["status"] == "success"
    assert "files.rcsb.org" in asked[0]
    assert "ebi.ac.uk" in asked[1]


@pytest.mark.network
def test_live_interfaces_for_1cbs():
    result = _tool("get_interfaces").run({"pdb_id": "1cbs"})
    assert result["status"] == "success", result
    assert result["data"]["n_interfaces"] >= 1
    assert result["data"]["interfaces"][0]["interface_area"] is not None
