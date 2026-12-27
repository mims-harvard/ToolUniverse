"""Unit test: InterProScan_get_job_results declares its finished-job result shape.

Regression: InterProScan_get_job_results on a FINISHED job delegates to the same
_fetch_results that InterProScan_scan_sequence uses, returning the full
{domains, domain_count, go_annotations, pathways, sequence_length} shape. Its
return_schema previously declared only the "not finished yet"
{job_id, job_status, message} branch, so the rich finished shape was undeclared
for this tool while the sibling scan_sequence declared it. The two tools now
agree on the finished shape.
"""
import glob
import json

import pytest


def _load(name):
    for f in glob.glob("src/tooluniverse/data/*.json"):
        try:
            data = json.load(open(f))
        except ValueError:
            continue
        if isinstance(data, list):
            for tool in data:
                if isinstance(tool, dict) and tool.get("name") == name:
                    return tool
    raise AssertionError(f"tool config not found: {name}")


def _branch_props(tool):
    """Collect every property declared across all oneOf branches of return_schema."""
    schema = tool["return_schema"]
    props = {}
    for branch in schema.get("oneOf", [schema]):
        props.update(branch.get("properties", {}))
    return props


@pytest.mark.unit
def test_get_job_results_declares_finished_fields():
    props = _branch_props(_load("InterProScan_get_job_results"))
    # Finished-job fields (via _fetch_results) must be declared.
    for field in ("domains", "domain_count", "go_annotations", "pathways", "sequence_length"):
        assert field in props, f"finished-job field not declared: {field}"
    # Pending-job fields must still be declared (not deleted).
    for field in ("job_id", "job_status", "message"):
        assert field in props, f"pending-job field dropped: {field}"


@pytest.mark.unit
def test_finished_shape_agrees_with_scan_sequence():
    results = _branch_props(_load("InterProScan_get_job_results"))
    scan = _branch_props(_load("InterProScan_scan_sequence"))
    # The finished-shape field definitions must match the sibling tool exactly.
    for field in ("domains", "domain_count", "go_annotations", "pathways", "sequence_length"):
        assert results[field] == scan[field], f"finished-shape mismatch on {field}"
