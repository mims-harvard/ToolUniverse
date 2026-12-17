import json
from pathlib import Path

from tooluniverse.default_config import default_tool_files

DATA = Path(default_tool_files["mcp_auto_loader_aimosti"]).parent

EXPECTED_HASHES = {
    "what_a_dna_file_reads": (
        "38e794aefd8e4afdf0e1fc274cbc08b26921609b8e253f7df0318a8af37d2136"
    ),
    "lookup_gene": ("9cac196ec01fd3ba68f123212b5ecfe52e5cc304b8c830277bc2926fd412b5b0"),
    "lookup_medication": (
        "c91a6a00234dd5fb2d5d1e7d6e743cb322480d93f3c6294bb77ef23528f7b692"
    ),
    "check_medications": (
        "90d5957a712d698edf88c13c05b5adb3a34aaed279f4c807666f48bb3430835b"
    ),
    "lookup_condition": (
        "daf23d1851d64f5fcf9931f22b304cd669b769e46953731d89774b795074448f"
    ),
    "search_guides": (
        "c3bee8dcd2c50de964cc1344e373919181b856c5a880647e2527a7206f2ce393"
    ),
    "get_guide": ("827c31024a9d8b692ff9a92bbe42f1c69005afe91033cadc459b099bb6f7ed23"),
}


def _config():
    config_path = Path(default_tool_files["mcp_auto_loader_aimosti"])
    return json.loads(config_path.read_text())[0]


def test_aimosti_loader_is_opt_in_allowlisted_and_contract_pinned():
    config = _config()
    contracts = {item["name"]: item for item in config["tool_contracts"]}

    assert config["server_url"] == "${AIMOSTI_MCP_URL}"
    assert config["required_api_keys"] == ["AIMOSTI_MCP_URL"]
    assert "optional_api_keys" not in config
    assert "http_headers_from_env" not in config
    assert config["tool_prefix"] == "aimosti_"
    assert config["strict_tool_contracts"] is True
    assert config["selected_tools"] == list(EXPECTED_HASHES)
    assert {
        name: item["contract_sha256"] for name, item in contracts.items()
    } == EXPECTED_HASHES
    assert all(item["annotations"]["readOnlyHint"] for item in contracts.values())
    assert all(
        not item["annotations"]["destructiveHint"] for item in contracts.values()
    )


def test_aimosti_reviewed_inputs_take_no_genotype_or_file():
    """The reviewed tools take a file type, a gene symbol, a medication or
    condition name, a guide slug or a search phrase, and refuse undeclared
    arguments, so no field exists for a genotype or a DNA file."""
    lock = json.loads((DATA / "mcp_contracts.lock.json").read_text())
    tools = lock["loaders"]["mcp_auto_loader_aimosti"]["tools"]

    assert sorted(tools) == sorted(EXPECTED_HASHES)
    for name, record in tools.items():
        schema = record["contract"]["inputSchema"]
        assert schema.get("additionalProperties") is False, name
        assert not {
            field
            for field in schema.get("properties", {})
            if "genotype" in field or "content" in field or "upload" in field
        }, name


def test_aimosti_medication_screen_is_capped_at_ten_names():
    """check_medications takes names only, at most ten per call."""
    lock = json.loads((DATA / "mcp_contracts.lock.json").read_text())
    tools = lock["loaders"]["mcp_auto_loader_aimosti"]["tools"]
    schema = tools["check_medications"]["contract"]["inputSchema"]

    assert list(schema["properties"]) == ["medications"]
    assert schema["properties"]["medications"]["maxItems"] == 10


def test_aimosti_loader_normalizes_without_requiring_structured_content():
    """Successful calls return structuredContent; a miss (unknown gene,
    medication, condition or guide) or an undeclared argument returns isError
    with plain text, so structuredContent is used when present but not
    required."""
    config = _config()

    assert config["normalize_mcp_result"] is True
    assert config.get("require_structured_content") is not True
