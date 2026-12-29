"""
OpenNeuro GraphQL API tool for ToolUniverse.

OpenNeuro is an open platform for validating and sharing brain imaging data
(BIDS format). It hosts 1000+ neuroimaging datasets (fMRI, EEG, MRI, etc.).

GraphQL API: https://openneuro.org/crn/graphql
No authentication required for public datasets. Public access.
"""

import copy
import requests

from .graphql_tool import GraphQLTool, remove_none_and_empty_values
from .tool_registry import register_tool

# Facet keys accepted by the OpenNeuro DatasetSearchInput type. Flat tool
# arguments matching these names are collected into the GraphQL `query` object
# variable ($q) for advancedSearch. Keys absent from this set (e.g. `first`)
# are treated as top-level query arguments instead.
_ADVANCED_SEARCH_FACETS = frozenset(
    {
        "ageRange",
        "authors",
        "bidsDatasetType",
        "bodyParts",
        "diagnosis",
        "keywords",
        "modality",
        "publicOnly",
        "scannerManufacturers",
        "sex",
        "species",
        "studyDomains",
        "subjectCountRange",
        "tasks",
        "tracerNames",
        "tracerRadionuclides",
    }
)

# The search index stores modalities and species in lower case and sex as
# "Male"/"Female". Any other spelling either matches nothing ("EEG") or is
# dropped so that every dataset matches ("female", "Human").
_SEXES = {"m": "Male", "male": "Male", "f": "Female", "female": "Female"}
_MODALITIES = {"fmri": "mri", "smri": "mri", "dwi": "mri", "fnirs": "nirs"}
# The index stores the common name, so the scientific one matches nothing.
_SPECIES = {
    "homo sapiens": "human",
    "mus musculus": "mouse",
    "rattus norvegicus": "rat",
    "macaca mulatta": "macaque",
    "danio rerio": "zebrafish",
}

_FILE_LIMIT = 200
# Above this many folders at the root, reading the whole tree costs a minute.
_FOLDER_LIMIT = 100


def _normalize_facets(facets):
    """Facets in the spelling the index stores; returns (facets, error)."""
    facets = dict(facets)
    for key in ("modality", "species"):
        if isinstance(facets.get(key), str):
            facets[key] = facets[key].strip().lower()
    if "species" in facets:
        facets["species"] = _SPECIES.get(facets["species"], facets["species"])
    if "modality" in facets:
        facets["modality"] = _MODALITIES.get(facets["modality"], facets["modality"])
    if "sex" in facets:
        sex = _SEXES.get(str(facets["sex"]).strip().lower())
        if sex is None:
            return facets, "sex must be 'Male' or 'Female'."
        facets["sex"] = sex
    if isinstance(facets.get("bidsDatasetType"), str):
        facets["bidsDatasetType"] = facets["bidsDatasetType"].strip().lower()
    return facets, None


@register_tool("OpenNeuroTool")
class OpenNeuroTool(GraphQLTool):
    """
    Tool for querying the OpenNeuro neuroimaging data repository.

    OpenNeuro stores brain imaging datasets in BIDS format including:
    - MRI, fMRI, EEG, MEG, PET datasets
    - Dataset metadata, subjects, tasks, modalities
    - Download information and analytics

    No authentication required for public datasets.
    """

    def __init__(self, tool_config: dict):
        endpoint_url = "https://openneuro.org/crn/graphql"
        super().__init__(tool_config, endpoint_url)

    def run(self, arguments):
        # advancedSearch needs flat facet args (species, sex, ...) assembled
        # into a single DatasetSearchInput object bound to the `query` variable
        # ($q). It can also return partial data alongside per-dataset permission
        # errors for private results, which the base GraphQLTool would discard;
        # tolerate that so the participantCount and pageInfo.count still return.
        if self.tool_config.get("name") == "OpenNeuro_advanced_search":
            return self._run_advanced_search(arguments)
        if self.tool_config.get("name") == "OpenNeuro_get_snapshot_files":
            return self._run_snapshot_files(arguments)
        arguments = dict(arguments or {})
        if isinstance(arguments.get("modality"), str):
            modality = arguments["modality"].strip().lower()
            arguments["modality"] = _MODALITIES.get(modality, modality)
        result = super().run(arguments)
        if (
            self.tool_config.get("name")
            in ("OpenNeuro_search_by_modality", "OpenNeuro_list_datasets")
            and result.get("status") == "success"
        ):
            connection = result.get("data", {}).get("datasets", {})
            page_info = connection.get("pageInfo", {})
            edges = connection.get("edges", [])
            has_more = bool(page_info.get("hasNextPage"))
            total = page_info.get("count")
            result["metadata"] = {
                "returned": len(edges),
                "total_results": total,
                "total_results_is_exact": total is not None,
                "has_more": has_more,
                "next_cursor": page_info.get("endCursor") if has_more else None,
                "result_set_complete": arguments.get("after") is None
                and total is not None
                and len(edges) == total,
            }
        return result

    def _run_snapshot_files(self, arguments):
        """The whole file tree, filtered by path and paged locally."""
        arguments = dict(arguments or {})
        path = str(arguments.pop("path_contains", None) or "")
        try:
            limit = int(arguments.pop("limit", None) or _FILE_LIMIT)
            offset = int(arguments.pop("offset", None) or 0)
        except (TypeError, ValueError):
            limit = offset = -1
        if limit < 1 or offset < 0:
            return {
                "status": "error",
                "error": "limit must be at least 1 and offset at least 0.",
            }

        folder = str(arguments.pop("folder", None) or "").strip("/")
        prefix = ""
        for part in folder.split("/") if folder else []:
            # Reading one folder takes a second; the whole tree of a large
            # dataset takes a minute.
            level = super().run({**arguments, "recursive": False})
            if level.get("status") != "success":
                return level
            entries = (level["data"].get("snapshot") or {}).get("files") or []
            folders = {f["filename"]: f["id"] for f in entries if f.get("directory")}
            if part not in folders:
                names = ", ".join(sorted(folders)[:20])
                return {
                    "status": "error",
                    "error": f"No folder '{prefix}{part}' in this snapshot. Folders "
                    f"there include: {names or 'none'}.",
                }
            arguments["tree"] = folders[part]
            prefix += f"{part}/"

        if not folder:
            # A default call must not walk a whole archive-sized tree: AOMIC
            # ds003097 has 941 root entries and 394,526 files (94 s), against
            # 1.8 s for its root.
            root = super().run({**arguments, "recursive": False})
            if root.get("status") != "success":
                return root
            entries = ((root.get("data") or {}).get("snapshot") or {}).get(
                "files"
            ) or []
            folder_names = sorted(f["filename"] for f in entries if f.get("directory"))
            if len(folder_names) > _FOLDER_LIMIT:
                root_files = [f for f in entries if not f.get("directory")]
                root_files.sort(key=lambda f: f["filename"])
                matching = [
                    f
                    for f in root_files
                    if path.lower() in (f.get("filename") or "").lower()
                ]
                page = matching[offset : offset + limit]
                root["data"]["snapshot"]["files"] = page
                root["metadata"] = {
                    "scope": "dataset root only",
                    "root_files": len(root_files),
                    "root_bytes": sum(f.get("size") or 0 for f in root_files),
                    "matching_files": len(matching),
                    "returned": len(page),
                    "offset": offset,
                    "has_more": offset + len(page) < len(matching),
                    "total_folders": len(folder_names),
                    "folders": folder_names[:50],
                    "folders_truncated": len(folder_names) > 50,
                    "note": (
                        f"This snapshot has {len(folder_names)} folders at its root, "
                        "so the whole file tree was not read; only the files in the "
                        "root are listed, and the counts cover those only. Pass "
                        "folder (e.g. folder='" + folder_names[0] + "') to list one "
                        "subtree, including its own subfolders."
                    ),
                }
                return root

        result = super().run({**arguments, "recursive": True})
        snapshot = (result.get("data") or {}).get("snapshot")
        if result.get("status") != "success" or not snapshot:
            return result
        files = []
        for item in snapshot.get("files") or []:
            if not item.get("directory"):
                item["filename"] = prefix + (item.get("filename") or "")
                files.append(item)
        files.sort(key=lambda f: f["filename"])
        matching = [
            f for f in files if path.lower() in (f.get("filename") or "").lower()
        ]
        page = matching[offset : offset + limit]
        snapshot["files"] = page
        has_more = offset + len(page) < len(matching)
        result["metadata"] = {
            "total_files": len(files),
            "total_bytes": sum(f.get("size") or 0 for f in files),
            "matching_files": len(matching),
            "matching_bytes": sum(f.get("size") or 0 for f in matching),
            "returned": len(page),
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + len(page) if has_more else None,
        }
        if has_more:
            result["metadata"]["note"] = (
                f"{len(page)} of {len(matching)} files shown. Pass "
                f"offset={offset + len(page)} for the next ones, or narrow with "
                "folder (e.g. 'sub-01/func') or path_contains."
            )
        return result

    def _other_diagnosis_spellings(self, query_obj):
        """Counts for the other capitalisations of a diagnosis.

        Submitters type the diagnosis themselves and the index is
        case-sensitive: 'epilepsy' and 'Epilepsy' are different sets.
        """
        given = query_obj["diagnosis"]
        others = {given.lower(), given.capitalize(), given.title()} - {given}
        counts = {}
        for value in sorted(others):
            response = requests.post(
                self.endpoint_url,
                json={
                    "query": "query($q: DatasetSearchInput!) { advancedSearch("
                    "query: $q, first: 1) { pageInfo { count } } }",
                    "variables": {"q": {**query_obj, "diagnosis": value}},
                },
                timeout=30,
            )
            data = (response.json() or {}).get("data") or {}
            count = ((data.get("advancedSearch") or {}).get("pageInfo") or {}).get(
                "count"
            )
            if count:
                counts[value] = count
        return counts

    def _run_advanced_search(self, arguments):
        try:
            arguments = copy.deepcopy(arguments or {})

            query_obj = {
                key: value
                for key, value in arguments.items()
                if key in _ADVANCED_SEARCH_FACETS and value is not None
            }
            query_obj, facet_error = _normalize_facets(query_obj)
            if facet_error:
                return {"status": "error", "error": facet_error}
            # Without this the page is padded with private datasets that come
            # back empty: 'eeg' counts 755 of which 490 are readable.
            query_obj.setdefault("publicOnly", True)
            top_level = {
                key: value
                for key, value in arguments.items()
                if key not in _ADVANCED_SEARCH_FACETS and value is not None
            }
            variables = dict(top_level)
            # Always send a (possibly empty) query object; DatasetSearchInput! is
            # non-null and an empty {} matches all datasets.
            variables["query"] = query_obj

            response = requests.post(
                self.endpoint_url,
                json={"query": self.query_schema, "variables": variables},
                timeout=30,
            )
            if not response.ok:
                return {
                    "status": "error",
                    "error": (
                        f"OpenNeuro advancedSearch API error: HTTP "
                        f"{response.status_code}: {response.text[:300]}"
                    ),
                }

            payload = response.json()
            data = payload.get("data")
            # OpenNeuro returns partial data with `errors` when some matched
            # datasets are not anonymously readable (those edges become null).
            # Keep the usable data (counts + readable nodes) and surface the
            # permission errors as a non-fatal note rather than failing.
            if not data:
                errors = payload.get("errors")
                return {
                    "status": "error",
                    "error": (
                        "OpenNeuro advancedSearch returned no data"
                        + (f": {errors}" if errors else "")
                    ),
                }

            raw_connection = data.get("advancedSearch") or {}
            raw_edges = raw_connection.get("edges") or []
            readable_on_page = sum(
                1
                for edge in raw_edges
                if isinstance(edge, dict) and isinstance(edge.get("node"), dict)
            )
            permission_omitted = len(raw_edges) - readable_on_page
            page_info = raw_connection.get("pageInfo") or {}
            has_more = bool(page_info.get("hasNextPage"))
            total = page_info.get("count")

            data = remove_none_and_empty_values({"data": data}).get("data", data)
            result = {
                "status": "success",
                "data": data,
                "metadata": {
                    "returned_readable": readable_on_page,
                    "permission_omitted_on_page": permission_omitted,
                    "total_results": total,
                    "total_results_is_exact": total is not None,
                    "has_more": has_more,
                    "next_cursor": page_info.get("endCursor") if has_more else None,
                    "result_set_complete": arguments.get("after") is None
                    and not has_more
                    and permission_omitted == 0
                    and total is not None
                    and readable_on_page == total,
                },
            }
            result["metadata"]["facet_values_sent"] = query_obj
            if query_obj.get("diagnosis"):
                try:
                    spellings = self._other_diagnosis_spellings(query_obj)
                except Exception:
                    # An extra convenience query must not lose the answer.
                    spellings = None
                if spellings:
                    result["metadata"]["other_diagnosis_spellings"] = spellings
            if payload.get("errors"):
                result["metadata"]["note"] = (
                    "Some matched datasets on this page are not anonymously readable; "
                    "their edges were omitted. Continue with next_cursor whenever has_more "
                    "is true; total_results and participantCount remain accurate."
                )
            return result
        except Exception as exc:  # never raise out of run()
            return {
                "status": "error",
                "error": f"OpenNeuro advancedSearch API error: {exc}",
            }
