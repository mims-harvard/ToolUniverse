"""STRING Database REST API Tool for protein-protein interaction data."""

import requests
from typing import Any, Dict, List
from .base_tool import BaseTool
from .species_forms import FORMS, TAXID_INT, species_params
from .species_rest_tool import SpeciesRESTTool
from .tool_registry import register_tool

STRING_BASE_URL = "https://string-db.org/api"

# Identifier-mapping endpoint. Only its responses carry the queryIndex ->
# submitted-identifier correspondence used by _annotate_mapping_coverage.
_STRING_IDS_ENDPOINT = "/json/get_string_ids"

# Upper bound on the follow-up requests _classify_missing may issue.
_MAX_MAPPING_PROBE_ROUNDS = 5

# Categories whose STRING label differs from the value our schema advertises.
# Every other enum value ('Process', 'Component', 'Function', 'KEGG',
# 'WikiPathways', 'COMPARTMENTS', 'TISSUES', 'DISEASES') matches STRING exactly.
_STRING_CATEGORY_LABELS = {"Reactome": "RCTM"}


@register_tool("STRINGRESTTool")
class STRINGRESTTool(BaseTool):
    """STRING Database REST API tool.
    Generic wrapper for STRING API endpoints defined in ppi_tools.json.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        parameter = tool_config.get("parameter", {})

        self.endpoint_template: str = fields.get("endpoint", "/tsv/network")
        self.required: List[str] = parameter.get("required", [])
        self.output_format: str = fields.get("return_format", "TSV")

    def _build_url(self) -> str:
        """Build URL for STRING API request."""
        return STRING_BASE_URL + self.endpoint_template

    def _build_params(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build parameters for STRING API request."""
        params = {}

        # Map protein IDs to STRING format
        if "protein_ids" in arguments:
            protein_ids = arguments["protein_ids"]
            if isinstance(protein_ids, list):
                params["identifiers"] = "\r".join(protein_ids)
            else:
                params["identifiers"] = str(protein_ids)

        # Add other parameters
        if "species" in arguments:
            params["species"] = arguments["species"]
        if "confidence_score" in arguments:
            params["required_score"] = int(arguments["confidence_score"] * 1000)
        if "limit" in arguments:
            params["limit"] = arguments["limit"]
        if "network_type" in arguments:
            params["network_type"] = arguments["network_type"]

        # Additional parameters for other endpoints
        if "caller_identity" in arguments:
            params["caller_identity"] = arguments["caller_identity"]
        if "echo_query" in arguments:
            params["echo_query"] = arguments["echo_query"]
        if "add_nodes" in arguments:
            params["add_nodes"] = arguments["add_nodes"]
        if "category" in arguments:
            params["category"] = arguments["category"]

        return params

    def _make_request(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Perform a GET request and handle common errors."""
        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()

            if self.output_format == "TSV":
                return self._parse_tsv_response(response.text)
            if self.output_format == "JSON":
                return response.json()

            try:
                return response.json()
            except (ValueError, KeyError):
                return self._parse_tsv_response(response.text)

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _parse_tsv_response(self, text: str) -> Dict[str, Any]:
        """Parse TSV response from STRING API."""
        lines = text.strip().split("\n")
        if len(lines) < 2:
            return {"data": [], "error": "No data returned"}

        header = lines[0].split("\t")
        data = [
            dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()
        ]

        return {"data": data, "header": header}

    @species_params(species=TAXID_INT)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        for param in self.required:
            if param not in arguments:
                error_msg = f"Missing required parameter: {param}"
                return {
                    "status": "error",
                    "data": {"error": error_msg},
                    "error": error_msg,
                }

        url = self._build_url()
        params = self._build_params(arguments)
        api_response = self._make_request(url, params)

        if "error" in api_response:
            return {
                "status": "error",
                "data": api_response,
                "error": api_response.get("error"),
            }

        # Feature-79B: STRING /json/enrichment ignores `category` param server-side.
        # Apply client-side filter when category is specified.
        category_filter = arguments.get("category")
        if category_filter:
            # STRING labels its own categories differently from our enum for
            # Reactome ('RCTM'). Comparing the enum value verbatim matched no
            # row, so a declared and schema-validated category returned zero
            # enriched terms as a success -- indistinguishable from "this gene
            # set has no Reactome enrichment".
            category_filter = _STRING_CATEGORY_LABELS.get(
                category_filter, category_filter
            )
            if isinstance(api_response, list):
                api_response = [
                    r for r in api_response if r.get("category") == category_filter
                ]
            elif isinstance(api_response, dict):
                data_list = api_response.get("data", [])
                if isinstance(data_list, list):
                    api_response["data"] = [
                        r for r in data_list if r.get("category") == category_filter
                    ]

        # Unwrap TSV parsed responses to avoid double-nesting
        # _parse_tsv_response returns {"data": [...], "header": [...]}
        # Without unwrapping, result would be {"data": {"data": [...], "header": [...]}}
        if (
            isinstance(api_response, dict)
            and "data" in api_response
            and "header" in api_response
        ):
            rows = api_response["data"]
            metadata = {"columns": api_response["header"]}
            # `limit` is documented as "Maximum number of interactions to return",
            # but STRING interprets it as a network node-expansion count and then
            # returns EVERY pairwise edge -- so limit=50 could yield 300+ rows.
            # Page those edges locally in a deterministic score order. Previously
            # we kept only the first `limit` and discarded the rest without any
            # way for an agent to retrieve them.
            limit = arguments.get("limit")
            interaction_offset = arguments.get("interaction_offset", 0)
            if (
                isinstance(interaction_offset, bool)
                or not isinstance(interaction_offset, int)
                or interaction_offset < 0
            ):
                return {
                    "status": "error",
                    "data": [],
                    "error": "interaction_offset must be a non-negative integer",
                }
            if isinstance(rows, list) and isinstance(limit, int):

                def _score(row):
                    try:
                        return float(row.get("score"))
                    except (TypeError, ValueError):
                        return -1.0

                all_rows = sorted(rows, key=_score, reverse=True)
                total_interactions = len(all_rows)
                rows = all_rows[interaction_offset : interaction_offset + limit]
                has_more = interaction_offset + len(rows) < total_interactions
                metadata.update(
                    {
                        "total_interactions": total_interactions,
                        "interaction_offset": interaction_offset,
                        "page_size": len(rows),
                        "has_more": has_more,
                        "next_interaction_offset": (
                            interaction_offset + len(rows) if has_more else None
                        ),
                        "result_set_complete": (
                            interaction_offset == 0 and len(rows) == total_interactions
                        ),
                    }
                )
                if total_interactions > len(rows):
                    metadata["truncated_to_limit"] = limit
            if isinstance(rows, list):
                rows = self._label_partners(rows, arguments)
                metadata["partner_note"] = (
                    "STRING returns each edge as an A/B pair and the queried "
                    "protein appears on either side, so `partner` names the "
                    "other end of each edge. Collect partners from `partner`, "
                    "not from preferredName_B alone."
                )
            return {
                "status": "success",
                "data": rows,
                "metadata": metadata,
            }

        if self.endpoint_template == _STRING_IDS_ENDPOINT and isinstance(
            api_response, list
        ):
            return self._annotate_mapping_coverage(api_response, arguments)

        return {"status": "success", "data": api_response}

    @staticmethod
    def _submitted_identifiers(arguments) -> List[str]:
        """Recover the submitted identifier list in the order STRING indexed it.

        `queryIndex` is a 0-based offset into the identifiers we posted, so the
        list has to be rebuilt exactly as _build_params serialized it.
        """
        protein_ids = arguments.get("protein_ids")
        if protein_ids is None:
            protein_ids = arguments.get("identifiers", [])
        if isinstance(protein_ids, list):
            return [str(p) for p in protein_ids]
        joined = str(protein_ids).replace("%0d", "\r").replace("\n", "\r")
        return [part for part in joined.split("\r") if part.strip()]

    def _annotate_mapping_coverage(self, records, arguments) -> Dict[str, Any]:
        """Report which submitted identifiers STRING did not return.

        STRING's /json/get_string_ids simply omits identifiers it does not
        return -- no placeholder row, no warning -- so a batch of 500 gene
        symbols could come back as 480 records with a plain "success" and the
        caller would only notice by diffing the returned `queryIndex` values
        against their own input. Silently shrinking the gene set skews every
        downstream enrichment, and this tool's whole job is validating that
        identifiers exist in STRING, so name the omissions explicitly.
        """
        submitted = self._submitted_identifiers(arguments)
        # `limit` is matches-per-identifier here (up to 10), so several records
        # can share one queryIndex -- correlate on distinct indices, not rows.
        returned_indices = {
            record["queryIndex"]
            for record in records
            if isinstance(record, dict) and isinstance(record.get("queryIndex"), int)
        }

        metadata: Dict[str, Any] = {
            "submitted_count": len(submitted),
            "mapped_count": len(returned_indices),
        }

        if not submitted or (records and not returned_indices):
            # Nothing to correlate against (no queryIndex in the response);
            # report the records as-is rather than inventing an omission list.
            metadata["unmapped_count"] = 0
            metadata["unmapped_identifiers"] = []
            return {"status": "success", "data": records, "metadata": metadata}

        missing = [
            identifier
            for index, identifier in enumerate(submitted)
            if index not in returned_indices
        ]

        if not returned_indices:
            metadata["unmapped_count"] = len(missing)
            metadata["unmapped_identifiers"] = missing
            error_msg = (
                f"STRING could not map any of the {len(submitted)} submitted "
                f"identifier(s): {', '.join(missing)}. Check the identifier "
                "spelling and that `species` matches the organism."
            )
            metadata["unmapped_note"] = error_msg
            return {
                "status": "error",
                "data": records,
                "metadata": metadata,
                "error": error_msg,
            }

        unmapped, duplicates = self._classify_missing(missing, arguments)
        metadata["mapped_count"] = len(returned_indices) + len(duplicates)
        metadata["unmapped_count"] = len(unmapped)
        metadata["unmapped_identifiers"] = unmapped

        if duplicates:
            metadata["duplicate_identifiers"] = duplicates
            metadata["duplicate_note"] = (
                f"{len(duplicates)} submitted identifier(s) resolve to a STRING "
                "protein that another submitted identifier already covers, and "
                "STRING keeps only the last of each such group: "
                f"{', '.join(duplicates)}. These are mapped, not missing."
            )
        if unmapped:
            metadata["unmapped_note"] = (
                f"{len(unmapped)} of {len(submitted)} submitted identifier(s) "
                "could not be mapped by STRING and are absent from `data`: "
                f"{', '.join(unmapped)}. Exclude them from downstream analyses "
                "or supply an alternative identifier type."
            )

        return {"status": "success", "data": records, "metadata": metadata}

    def _classify_missing(self, missing, arguments):
        """Split absent identifiers into truly unmapped vs. collapsed duplicates.

        An index absent from the response does not always mean STRING failed to
        map it: STRING also de-duplicates by resolved protein, keeping only the
        LAST identifier of every group that resolves to the same entry. Querying
        ['TP53', 'P04637'] returns one record at queryIndex 1, so calling TP53
        "not found in STRING" would be flatly wrong. Re-query the absent ones on
        their own -- whatever STRING returns then was a collapsed duplicate,
        whatever it still omits is genuinely unmapped. A round that resolves
        nothing proves the remainder is unmappable, so this terminates quickly
        (usually after one extra request, and none at all when nothing is
        missing).
        """
        duplicates = []
        remaining = list(missing)
        # One round per alias-group member is needed in theory; cap the extra
        # requests so a pathological input cannot fan out into a request storm.
        for _ in range(min(len(missing), _MAX_MAPPING_PROBE_ROUNDS)):
            if not remaining:
                break
            probe = self._make_request(
                self._build_url(),
                self._build_params({**arguments, "protein_ids": remaining}),
            )
            if not isinstance(probe, list):
                # Probe failed (network/API error); stay conservative and treat
                # the remainder as unmapped rather than claiming it mapped.
                break
            resolved = {
                record["queryIndex"]
                for record in probe
                if isinstance(record, dict)
                and isinstance(record.get("queryIndex"), int)
            }
            if not resolved:
                break
            duplicates.extend(
                identifier
                for index, identifier in enumerate(remaining)
                if index in resolved
            )
            remaining = [
                identifier
                for index, identifier in enumerate(remaining)
                if index not in resolved
            ]
        return remaining, duplicates

    @staticmethod
    def _label_partners(rows, arguments):
        """Name the non-queried end of each edge.

        STRING orders every edge as A/B by internal ID, not by what was asked
        for, so the queried protein turns up as `preferredName_A` on some rows
        and `preferredName_B` on others. Reading `preferredName_B` alone -- the
        obvious thing to do -- silently drops every edge where the query landed
        in the A column, which is roughly half of them.
        """
        queried = arguments.get("protein_ids") or arguments.get("identifiers") or []
        if isinstance(queried, str):
            queried = [
                q.strip() for q in queried.replace("%0d", "\n").split() if q.strip()
            ]
        wanted = {str(q).strip().upper() for q in queried if str(q).strip()}
        for row in rows:
            if not isinstance(row, dict):
                continue
            a = str(row.get("preferredName_A") or "")
            b = str(row.get("preferredName_B") or "")
            if wanted and a.upper() in wanted and b.upper() not in wanted:
                row["partner"] = b
            elif wanted and b.upper() in wanted and a.upper() not in wanted:
                row["partner"] = a
            else:
                # Self-edge, or neither side matched (alias/ID mismatch): leave
                # the caller both names rather than guessing one.
                row["partner"] = None
        return rows


@register_tool("STRINGNetworkTool")
class STRINGNetworkTool(SpeciesRESTTool):
    """A STRING network tool that names what each submitted identifier became.

    STRING resolves every submitted identifier before it builds a network, and
    the network response says nothing about that step. Two things are lost:

    * **An identifier STRING does not know is dropped in silence.** Measured
      live on 2026-12-29, ``STRING_get_network`` with
      ``identifiers='BRCA1\\rBRCA2\\rNOTAGENE123'`` and ``limit=0`` answered
      ``status: success`` with one edge between BRCA1 and BRCA2 -- three
      proteins in, two out, and nothing marking the third as absent.
      ``STRING_get_interaction_partners`` with ``'TP53\\rNOTAGENE123'`` answered
      2,396 partners of TP53, also as a plain success. (A single unknown
      identifier does 404, so only the mixed case is quiet, which is the case a
      batch is in.)
    * **An identifier that resolved to another protein is never named as
      such.** ``MLL`` resolves to ``KMT2A``; the edges say KMT2A and no part of
      the answer says the caller's MLL is that row. With ``limit > 0`` the
      response also holds neighbours, so a name in a row is not evidence that
      it was a query.

    STRING's ``/json/get_string_ids`` is the only response that carries the
    ``queryIndex`` -> submitted-identifier correspondence, so the coverage block
    is built from it -- but only when the network response cannot answer on its
    own. When every submitted identifier appears verbatim as an endpoint of a
    returned edge, nothing was renamed and nothing was dropped, and no extra
    request is made.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = super().run(arguments)
        if not isinstance(result, dict) or result.get("status") != "success":
            return result
        if not isinstance(arguments, dict):
            return result
        return self._annotate_query_coverage(result, arguments)

    @staticmethod
    def _submitted(arguments: Dict[str, Any]) -> List[str]:
        """The identifiers as submitted, in the order STRING indexes them.

        ``queryIndex`` is a 0-based offset into the list posted to STRING, so
        the split has to match the separator the configs document: a carriage
        return, its percent-encoding, or a newline. Splitting on whitespace --
        which `_label_partners` does for a different purpose -- would break
        every identifier that contains a space.
        """
        raw = arguments.get("identifiers")
        if isinstance(raw, list):
            return [str(part).strip() for part in raw if str(part).strip()]
        if raw is None:
            return []
        joined = str(raw).replace("%0d", "\r").replace("\n", "\r")
        return [part.strip() for part in joined.split("\r") if part.strip()]

    @staticmethod
    def _network_names(rows: Any) -> set:
        """Every protein name and STRING id that appears on a returned edge."""
        names = set()
        if not isinstance(rows, list):
            return names
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key in (
                "stringId_A",
                "stringId_B",
                "preferredName_A",
                "preferredName_B",
            ):
                value = row.get(key)
                if value:
                    names.add(str(value).strip().upper())
        return names

    def _resolve_identifiers(
        self, identifiers: List[str], species: Any
    ) -> Dict[str, Any]:
        """Ask STRING what each identifier resolves to.

        Returns ``{"records": [...], "ok": bool}``. A failed probe reports
        ``ok: False`` so the caller states that resolution was not checked
        rather than claiming an identifier is unknown.
        """
        try:
            response = requests.post(
                STRING_BASE_URL + _STRING_IDS_ENDPOINT,
                data={
                    "identifiers": "\r".join(identifiers),
                    "species": species,
                    "caller_identity": "tooluniverse",
                },
                timeout=30,
            )
            if response.status_code != 200:
                return {"records": [], "ok": False}
            payload = response.json()
        except (requests.exceptions.RequestException, ValueError):
            return {"records": [], "ok": False}
        if not isinstance(payload, list):
            return {"records": [], "ok": False}
        return {"records": payload, "ok": True}

    def _annotate_query_coverage(
        self, result: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        submitted = self._submitted(arguments)
        if not submitted:
            return result

        rows = result.get("data")
        in_network = self._network_names(rows)
        verbatim = [s for s in submitted if s.upper() in in_network]

        coverage: Dict[str, Any] = {"submitted": submitted}
        if len(verbatim) == len(submitted):
            # Every identifier is an endpoint of a returned edge under the name
            # it was submitted with: STRING neither renamed nor dropped one, and
            # the mapping endpoint has nothing to add.
            coverage["resolved"] = [
                {"submitted": name, "preferred_name": name, "renamed": False}
                for name in submitted
            ]
            coverage["unresolved_identifiers"] = []
            coverage["mapping_checked"] = False
            return self._with_coverage(result, coverage)

        species = self._probe_species(arguments)
        probe = self._resolve_identifiers(submitted, species)
        coverage["mapping_checked"] = probe["ok"]
        if not probe["ok"]:
            coverage["note"] = (
                "STRING's identifier-mapping endpoint could not be reached, so "
                f"{len(submitted) - len(verbatim)} of {len(submitted)} submitted "
                "identifier(s) are not confirmed present in the returned network. "
                "An identifier STRING cannot map is dropped without an error; run "
                "STRING_map_identifiers to check them."
            )
            return self._with_coverage(result, coverage)

        by_index = {
            record["queryIndex"]: record
            for record in probe["records"]
            if isinstance(record, dict) and isinstance(record.get("queryIndex"), int)
        }
        resolved, missing = [], []
        for index, name in enumerate(submitted):
            record = by_index.get(index)
            if record is None:
                missing.append(name)
                continue
            preferred = record.get("preferredName")
            resolved.append(
                {
                    "submitted": name,
                    "string_id": record.get("stringId"),
                    "preferred_name": preferred,
                    "renamed": bool(preferred)
                    and str(preferred).upper() != name.upper(),
                    "in_returned_network": bool(
                        {
                            str(record.get("stringId") or "").upper(),
                            str(preferred or "").upper(),
                        }
                        & in_network
                    ),
                }
            )

        # STRING also omits an identifier that resolves to the same protein as a
        # LATER submitted one, keeping only the last of each such group:
        # 'MLL\rKMT2A' answers queryIndex 1 only. Re-asking the omitted ones on
        # their own tells a collapsed alias from a name STRING does not know --
        # calling MLL "unknown to STRING" would be flatly wrong. One extra
        # request, and only when something was omitted.
        aliases = []
        if missing:
            retry = self._resolve_identifiers(missing, species)
            if retry["ok"]:
                retried = {
                    record["queryIndex"]: record
                    for record in retry["records"]
                    if isinstance(record, dict)
                    and isinstance(record.get("queryIndex"), int)
                }
                still_missing = []
                for index, name in enumerate(missing):
                    record = retried.get(index)
                    if record is None:
                        still_missing.append(name)
                        continue
                    preferred = record.get("preferredName")
                    aliases.append(name)
                    resolved.append(
                        {
                            "submitted": name,
                            "string_id": record.get("stringId"),
                            "preferred_name": preferred,
                            "renamed": bool(preferred)
                            and str(preferred).upper() != name.upper(),
                            "in_returned_network": bool(
                                {
                                    str(record.get("stringId") or "").upper(),
                                    str(preferred or "").upper(),
                                }
                                & in_network
                            ),
                        }
                    )
                missing = still_missing

        resolved.sort(key=lambda row: submitted.index(row["submitted"]))
        coverage["resolved"] = resolved
        coverage["unresolved_identifiers"] = missing

        notes = []
        if missing:
            notes.append(
                f"{len(missing)} of {len(submitted)} submitted identifier(s) could "
                f"not be mapped by STRING and are absent from the network: "
                f"{', '.join(missing)}. STRING drops an unmappable identifier "
                "without an error, so this is not evidence that the protein has no "
                "interactions."
            )
        renamed = [row for row in resolved if row["renamed"]]
        if renamed:
            notes.append(
                "STRING resolved "
                + "; ".join(
                    f"{row['submitted']} to {row['preferred_name']}" for row in renamed
                )
                + ". Rows name the resolved protein, not the identifier submitted."
            )
        if aliases:
            notes.append(
                f"{', '.join(aliases)} resolve(s) to a protein another submitted "
                "identifier also covers; STRING returns one row for such a group."
            )
        absent = [
            row["submitted"]
            for row in resolved
            if row.get("in_returned_network") is False
        ]
        if absent:
            notes.append(
                f"{', '.join(absent)} mapped but appear(s) on no returned edge: "
                "no partner met required_score, or the partner fell outside this "
                "page. This is a property of the request, not of the protein."
            )
        if notes:
            coverage["note"] = " ".join(notes)
        return self._with_coverage(result, coverage)

    def _probe_species(self, arguments: Dict[str, Any]) -> Any:
        """The species in the one spelling STRING's mapping endpoint accepts."""
        declared = self.tool_config.get("fields", {}).get("species_params") or {}
        form_name = declared.get("species")
        value = arguments.get("species", 9606)
        if form_name and isinstance(value, (str, int, float)):
            converted, error = FORMS[form_name].convert(value, "species")
            if not error:
                return converted
        return value

    @staticmethod
    def _with_coverage(
        result: Dict[str, Any], coverage: Dict[str, Any]
    ) -> Dict[str, Any]:
        metadata = result.get("metadata")
        if isinstance(metadata, dict):
            metadata["query_coverage"] = coverage
        else:
            result["metadata"] = {"query_coverage": coverage}
        return result
