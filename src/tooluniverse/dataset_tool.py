import json
import os
import threading
from copy import deepcopy

import pandas as pd

from .answer_status import with_success_status
from .base_tool import BaseTool
from .utils import download_from_hf
from .tool_registry import register_tool

# Parsed tables of this process, by source (see DatasetTool._shared_table).
_TABLES = {}
_TABLES_LOCK = threading.Lock()


class _DatasetUnavailable(Exception):
    """A dataset that cannot be used, with the reason to tell the caller."""


def _read_table(path):
    """Read a dataset file into a DataFrame with clean headers and no NaN."""
    name = os.path.basename(path)
    if path.endswith(".csv"):
        table = pd.read_csv(path)
    elif path.endswith((".tsv", ".txt")):
        table = pd.read_csv(path, sep="\t")
    elif path.endswith(".xlsx"):
        table = pd.read_excel(path)
    elif path.endswith(".pkl"):
        table = pd.read_pickle(path)
    elif path.endswith(".parquet"):
        try:
            table = pd.read_parquet(path)
        except ImportError as exc:
            # pandas needs pyarrow or fastparquet for parquet and neither is a
            # ToolUniverse dependency.
            raise _DatasetUnavailable(
                f"{name} is a parquet file and pandas has no parquet engine "
                "installed. Run `pip install pyarrow` (or fastparquet) to use "
                f"this tool. Underlying error: {exc}"
            ) from exc
    else:
        raise _DatasetUnavailable(
            f"Unsupported dataset format: {name}. "
            "Supported: .csv, .tsv, .txt, .xlsx, .pkl, .parquet."
        )
    table.columns = table.columns.str.strip()
    # Empty strings instead of NaN, for searching
    return table.fillna("")


@register_tool("DatasetTool")
class DatasetTool(BaseTool):
    """
    Tool to search and filter the DrugBank vocabulary dataset.
    Provides functionality to search drugs by name, ID, synonyms and filter by various criteria.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.dataset = None
        self.query_schema = tool_config[
            "query_schema"
        ]  # TODO: Move query_schema to BaseTool
        self.parameters = tool_config["parameter"][
            "properties"
        ]  # TODO: Move parameters to BaseTool
        self._load_error = None

    def _load_dataset(self):
        """Point self.dataset at the shared table, or record why there is none."""
        self._load_error = None
        try:
            self.dataset = self._shared_table()
        except _DatasetUnavailable as e:
            self._load_error = str(e)
        except Exception as e:
            self._load_error = f"Could not load the dataset: {e}"

    def _shared_table(self):
        """The parsed table of this tool's file, read once per process.

        Several tools use one file, and a hosted server makes an instance per
        user, so instances share the table. No method changes it. A failure is
        not kept: the next question tries again.
        """
        source = self.tool_config.get("hf_dataset_path")
        if source:
            key = json.dumps(source, sort_keys=True, default=str)
        else:
            path = self._local_path()
            key = (path, os.stat(path).st_mtime_ns)
        with _TABLES_LOCK:
            table = _TABLES.get(key)
            if table is None:
                if source:
                    result = download_from_hf(self.tool_config)
                    if not result.get("success", False):
                        raise _DatasetUnavailable(
                            f"Failed to download the dataset: {result.get('error')}"
                        )
                    path = result["local_path"]
                table = _TABLES[key] = _read_table(path)
            return table

    def _local_path(self):
        path = self.tool_config.get("local_dataset_path")
        if not path:
            raise _DatasetUnavailable("No dataset path provided in tool configuration")
        if not os.path.isabs(path):
            # Relative to the project root, two levels above src/tooluniverse
            root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            path = os.path.join(root, path)
        return path

    def _is_empty(self):
        """Load the table if no question has done so yet; True when there is none."""
        if self.dataset is None:
            self._load_dataset()
        return self.dataset is None or self.dataset.empty

    def run(self, arguments):
        """Main entry point for the tool."""
        if self._is_empty():
            return {
                "status": "error",
                "error": getattr(self, "_load_error", None)
                or "Dataset not loaded or is empty",
            }

        query_params = deepcopy(self.query_schema)
        expected_param_names = self.parameters.keys()

        # Prepare API parameters from arguments
        for k in expected_param_names:
            if k in arguments and arguments[k] is not None:
                query_params[k] = arguments[k]

        # Determine operation based on arguments - completely separate functions
        if "field" in query_params:
            # Use dedicated filter function
            return with_success_status(self._drugbank_filter(query_params))
        elif "query" in query_params:
            # Use dedicated search function
            return with_success_status(self._drugbank_search(query_params))
        else:
            return {
                "status": "error",
                "error": "Invalid arguments: must provide either 'query' for search or 'field' for filtering",
            }

    # ==================== SEARCH FUNCTIONALITY ====================

    def _drugbank_search(self, arguments):
        """
        Search drugs by name, ID, synonyms, or other fields using text-based queries.

        This function is dedicated to text-based searching across specified fields.
        It performs substring or exact matching based on user preferences.

        Args:
            arguments (dict): Search parameters including:
                - query (str): Text to search for
                - search_fields (list): Fields to search in
                - case_sensitive (bool): Whether search is case sensitive
                - exact_match (bool): Whether to perform exact matching
                - limit (int): Maximum number of results

        Returns
            dict: Search results with matched records and metadata
        """
        query = arguments.get("query", "")
        search_fields = arguments.get("search_fields")
        case_sensitive = arguments.get("case_sensitive", False)
        exact_match = arguments.get("exact_match", False)
        # _drugbank_search backs multiple registered tool names with
        # different declared `limit` defaults (e.g. diqt_search default 100
        # vs drugbank_full_search/dict_search/etc default 10). Read the
        # per-instance declared default instead of hardcoding one limit for
        # every tool routed through this handler.
        limit = arguments.get(
            "limit", self.parameters.get("limit", {}).get("default", 50)
        )

        if not query:
            return {
                "status": "error",
                "error": "Query parameter is required for search",
            }

        # Prepare search query
        if not case_sensitive:
            query = query.lower()

        fields = [f for f in search_fields or [] if f in self.dataset.columns]
        if not fields:
            return {
                "status": "error",
                "error": f"None of the search_fields {search_fields} is in the "
                f"dataset. Available fields: {list(self.dataset.columns)}",
            }
        matches = []  # (row number, fields that matched)
        for number, cells in enumerate(zip(*(self.dataset[f] for f in fields))):
            matched_fields = []
            for field, cell in zip(fields, cells):
                field_value = str(cell)
                if not case_sensitive:
                    field_value = field_value.lower()

                if not exact_match:
                    matched = query in field_value
                elif field.lower() == "synonyms" and "|" in field_value:
                    # TODO: rename corresponding columns in each dataset to
                    # `synonyms` and use `|` to separate keywords
                    matched = query in [s.strip() for s in field_value.split("|")]
                else:
                    matched = query == field_value
                if matched:
                    matched_fields.append(field)
            if matched_fields:
                matches.append((number, matched_fields))

        shown = matches[: max(limit, 1)]
        rows = self.dataset.iloc[[number for number, _ in shown]]
        results = []
        for (_, row), (_, matched_fields) in zip(rows.iterrows(), shown):
            result_row = row.to_dict()
            # Convert numpy arrays and pandas types to regular Python types for JSON serialization
            for key, value in result_row.items():
                if hasattr(value, "tolist"):  # numpy array
                    result_row[key] = value.tolist()
                elif hasattr(value, "item"):  # numpy/pandas scalar
                    # Get the Python native value
                    native_val = value.item()
                    # Keep score/numeric fields as numbers
                    if "score" in key.lower() or "count" in key.lower():
                        result_row[key] = native_val
                    # For ID fields, convert integer-like floats to strings
                    elif (
                        "id" in key.lower()
                        and isinstance(native_val, float)
                        and native_val == int(native_val)
                    ):
                        result_row[key] = str(int(native_val))
                    else:
                        result_row[key] = native_val
                # Convert regular Python float
                elif isinstance(value, float) and not isinstance(value, bool):
                    # NaN becomes None to match schema null expectation
                    if value != value:
                        result_row[key] = None
                    # Keep score/numeric fields as numbers
                    elif "score" in key.lower() or "count" in key.lower():
                        result_row[key] = value
                    # For ID fields, convert integer-like floats to strings
                    elif "id" in key.lower() and value == int(value):
                        result_row[key] = str(int(value))
                # Convert numeric string to number if key contains 'score' or similar numeric fields
                elif (
                    isinstance(value, str)
                    and "score" in key.lower()
                    and value.replace(".", "", 1).replace("-", "", 1).isdigit()
                ):
                    # Try to convert numeric strings to numbers for schema validation
                    try:
                        if "." in value:
                            result_row[key] = float(value)
                        else:
                            result_row[key] = int(value) if value else None
                    except (ValueError, TypeError):
                        pass  # Keep as string if conversion fails
            result_row["matched_fields"] = matched_fields
            results.append(result_row)

        return {
            "query": arguments.get("query"),
            "total_results": len(matches),
            "returned_results": len(results),
            "results": results,
            "search_parameters": {
                "search_fields": search_fields,
                "case_sensitive": case_sensitive,
                "exact_match": exact_match,
                "limit": limit,
            },
        }

    # ==================== FILTER FUNCTIONALITY ====================

    def _drugbank_filter(self, arguments):
        """
        Filter drugs based on specific criteria and field-based conditions.

        This function is dedicated to criteria-based filtering using simple field-condition-value parameters.
        It supports filter types like contains, starts_with, ends_with, exact, not_empty.

        Args:
            arguments (dict): Filter parameters including:
                - field (str): Field name to filter on
                - condition (str): Type of condition (contains, starts_with, ends_with, exact, not_empty)
                - value (str): Value to filter by (optional for not_empty condition)
                - limit (int): Maximum number of results

        Returns
            dict: Filtered results with matched records and applied filters
        """
        field = arguments.get("field")
        condition = arguments.get("condition")
        value = arguments.get("value", "")
        # _drugbank_filter backs multiple registered tool names too; read
        # the per-instance declared default rather than hardcoding one.
        limit = arguments.get(
            "limit", self.parameters.get("limit", {}).get("default", 100)
        )

        if not field or not condition:
            return {
                "status": "error",
                "error": "Both 'field' and 'condition' parameters are required for filtering",
            }

        if field not in self.dataset.columns:
            return {
                "status": "error",
                "error": f"Field '{field}' not found in dataset. Available fields: {list(self.dataset.columns)}",
            }

        # Check if value is required for this condition
        if condition != "not_empty" and not value:
            return {
                "status": "error",
                "error": f"'value' parameter is required for condition '{condition}'",
            }

        filtered_data = self.dataset
        applied_filter = ""

        try:
            if condition == "contains":
                mask = filtered_data[field].str.contains(value, case=False, na=False)
                applied_filter = f"{field} contains '{value}'"

            elif condition == "starts_with":
                mask = filtered_data[field].str.startswith(value, na=False)
                applied_filter = f"{field} starts with '{value}'"

            elif condition == "ends_with":
                mask = filtered_data[field].str.endswith(value, na=False)
                applied_filter = f"{field} ends with '{value}'"

            elif condition == "exact":
                mask = filtered_data[field] == value
                applied_filter = f"{field} equals '{value}'"

            elif condition == "not_empty":
                mask = (filtered_data[field] != "") & (filtered_data[field].notna())
                applied_filter = f"{field} is not empty"

            else:
                return {
                    "status": "error",
                    "error": f"Unknown condition '{condition}'. Supported: contains, starts_with, ends_with, exact, not_empty",
                }

            filtered_data = filtered_data[mask]

        except Exception as e:
            return {"status": "error", "error": f"Error applying filter: {str(e)}"}

        # Apply limit and convert to dict
        results = filtered_data.head(limit).to_dict("records")

        # Convert numpy arrays and pandas types to regular Python types for JSON serialization
        for result_row in results:
            for key, value in result_row.items():
                if hasattr(value, "tolist"):  # numpy array
                    result_row[key] = value.tolist()
                elif hasattr(value, "item"):  # numpy/pandas scalar
                    # Get the Python native value
                    native_val = value.item()
                    # Keep score/numeric fields as numbers
                    if "score" in key.lower() or "count" in key.lower():
                        result_row[key] = native_val
                    # For ID fields, convert integer-like floats to strings
                    elif (
                        "id" in key.lower()
                        and isinstance(native_val, float)
                        and native_val == int(native_val)
                    ):
                        result_row[key] = str(int(native_val))
                    else:
                        result_row[key] = native_val
                # Convert regular Python float
                elif isinstance(value, float) and not isinstance(value, bool):
                    # NaN becomes None to match schema null expectation
                    if value != value:
                        result_row[key] = None
                    # Keep score/numeric fields as numbers
                    elif "score" in key.lower() or "count" in key.lower():
                        result_row[key] = value
                    # For ID fields, convert integer-like floats to strings
                    elif "id" in key.lower() and value == int(value):
                        result_row[key] = str(int(value))
                # Convert numeric string to number if key contains 'score' or similar numeric fields
                elif (
                    isinstance(value, str)
                    and "score" in key.lower()
                    and value.replace(".", "", 1).replace("-", "", 1).isdigit()
                ):
                    # Try to convert numeric strings to numbers for schema validation
                    try:
                        if "." in value:
                            result_row[key] = float(value)
                        else:
                            result_row[key] = int(value) if value else None
                    except (ValueError, TypeError):
                        pass  # Keep as string if conversion fails

        return {
            "total_matches": len(filtered_data),
            "returned_results": len(results),
            "results": results,
            "applied_filter": applied_filter,
            "filter_parameters": {
                "field": field,
                "condition": condition,
                "value": value if condition != "not_empty" else None,
                "limit": limit,
            },
        }

    # ==================== UTILITY FUNCTIONS ====================

    def get_dataset_info(self):
        """Get information about the loaded dataset."""
        if self._is_empty():
            return {
                "status": "error",
                "error": getattr(self, "_load_error", None)
                or "Dataset not loaded or is empty",
            }

        return {
            "total_records": len(self.dataset),
            "columns": list(self.dataset.columns),
            "sample_record": (
                self.dataset.iloc[0].to_dict() if len(self.dataset) > 0 else None
            ),
        }
