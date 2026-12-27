"""
SIMBAD Tool for ToolUniverse

This tool provides access to the SIMBAD astronomical database,
allowing queries for astronomical objects by name, coordinates, or identifiers.

Mirrors
-------
SIMBAD's home at ``simbad.cds.unistra.fr`` is served from Strasbourg, and CDS
reports a cybersecurity incident there that has taken systems offline; every
path under ``/simbad/`` answers its "Page unavailable - CDS" page with status
404 while the site root still answers 200. CDS's own status page points users
at mirrors instead.

So each service is tried against an ordered list of hosts rather than one
hardcoded address: the Strasbourg original first, so it is used again the
moment it comes back with no further change here, then the mirrors. A host that
cannot answer -- a connection failure, a timeout, a 5xx, or Strasbourg's
unavailable page -- moves on to the next one, and every success reports which
host answered, because a mirror can carry older data than the original.
"""

import re
import requests
from typing import Dict, Any, List, Optional, Sequence, Tuple
from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import error_payload

# Ordered most-preferred first. CDS stays first: it is the authoritative host
# and the one that is current, so the day the incident ends it is used again
# without a code change. The mirrors are the ones CDS's own status page names.
SIMBAD_SCRIPT_MIRRORS: Tuple[str, ...] = (
    "https://simbad.cds.unistra.fr/simbad/sim-script",
    "https://simbad.idia.ac.za/simbad/sim-script",
    "https://simbad.cfa.harvard.edu/simbad/sim-script",
)

SIMBAD_TAP_MIRRORS: Tuple[str, ...] = (
    "https://simbad.cds.unistra.fr/simbad/sim-tap/sync",
    "https://simbad.idia.ac.za/simbad/sim-tap/sync",
    "https://simbad.cfa.harvard.edu/simbad/sim-tap/sync",
)

# What CDS documents about how far behind each mirror is. Reported with every
# answer that does not come from the authoritative host, because a caller
# comparing against a published catalogue needs to know.
MIRROR_NOTES = {
    "simbad.cds.unistra.fr": None,
    "simbad.idia.ac.za": (
        "Answered by the IDIA mirror (South Africa) because the authoritative "
        "CDS host in Strasbourg is unavailable. A mirror can carry data older "
        "than CDS."
    ),
    "simbad.cfa.harvard.edu": (
        "Answered by the CfA Harvard mirror because the authoritative CDS host "
        "in Strasbourg is unavailable. CDS documents this mirror as holding "
        "data ingested up to 2026-10-14."
    ),
}

CDS_STATUS_URL = "https://cds.unistra.fr/"


def _host_of(url: str) -> str:
    return url.split("/")[2] if "//" in url else url


def _is_strasbourg_unavailable_page(response: requests.Response) -> bool:
    """Strasbourg answers 404 with a branded page, not a real "no such path".

    Treating it as a 404 would make a down host look like a bad request and
    stop the failover, so it is recognised and the next mirror is tried.
    """
    if response.status_code != 404:
        return False
    body = (response.text or "")[:2000]
    return "Page unavailable" in body and "CDS" in body


def _is_html_page(response: requests.Response) -> bool:
    """A maintenance or bot-check page; script and TAP answers are never HTML."""
    text = response.text
    if not isinstance(text, str):
        return False
    return text.lstrip()[:15].lower().startswith(("<!doctype html", "<html"))


def post_to_first_available_mirror(
    mirrors: Sequence[str],
    data: Dict[str, Any],
    timeout: int,
) -> Tuple[Optional[requests.Response], Optional[str], List[str]]:
    """POST to each mirror in turn until one answers.

    Returns ``(response, url_that_answered, attempts)``. ``attempts`` records
    what every host said, so an all-mirrors-down error can name each one
    instead of only the last.
    """
    attempts: List[str] = []
    for url in mirrors:
        host = _host_of(url)
        try:
            response = requests.post(url, data=data, timeout=timeout)
        except requests.Timeout:
            attempts.append(f"{host}: timed out after {timeout}s")
            continue
        except requests.RequestException as err:
            attempts.append(f"{host}: {err.__class__.__name__}: {err}")
            continue
        if _is_strasbourg_unavailable_page(response):
            attempts.append(f"{host}: service unavailable (CDS incident page)")
            continue
        if response.status_code >= 500:
            attempts.append(f"{host}: HTTP {response.status_code}")
            continue
        if response.status_code == 200 and _is_html_page(response):
            attempts.append(f"{host}: answered with a web page instead of data")
            continue
        if response.status_code >= 400:
            # A real client error is the same on every mirror, so report it
            # rather than spending the other hosts on it.
            attempts.append(f"{host}: HTTP {response.status_code}")
            return response, url, attempts
        attempts.append(f"{host}: HTTP {response.status_code}")
        return response, url, attempts
    return None, None, attempts


@register_tool("SIMBADTool")
class SIMBADTool(BaseTool):
    """
    Query the SIMBAD astronomical database for object information.

    SIMBAD (Set of Identifications, Measurements, and Bibliography for Astronomical Data)
    is a comprehensive database of astronomical objects beyond the Solar System.
    """

    def __init__(
        self,
        tool_config,
        base_url=None,
    ):
        super().__init__(tool_config)
        # One explicit address overrides the list, so a caller or a test can
        # pin a single host; otherwise every mirror is available in order.
        self.base_url = base_url
        self.mirrors = (base_url,) if base_url else SIMBAD_SCRIPT_MIRRORS

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute a SIMBAD query based on the provided arguments.

        Args:
            arguments: Dictionary containing query parameters

        Returns:
            Dictionary containing query results or error information
        """
        query_type = arguments.get("query_type", "object_name")

        if query_type == "object_name":
            return self._query_by_name(arguments)
        elif query_type == "coordinates":
            return self._query_by_coordinates(arguments)
        elif query_type == "identifier":
            return self._query_by_identifier(arguments)
        else:
            return {"status": "error", "error": f"Unknown query_type: {query_type}"}

    def _query_by_name(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Query SIMBAD by object name.

        Args:
            arguments: Must contain 'object_name' parameter

        Returns:
            Dictionary containing object information
        """
        object_name = arguments.get("object_name")
        if not isinstance(object_name, str) or not object_name.strip():
            return error_payload(
                "object_name parameter is required for query_type='object_name'"
            )
        object_name = object_name.strip()
        if "\n" in object_name or "\r" in object_name:
            return error_payload("object_name must not contain line breaks")

        output_format = arguments.get("output_format", "basic")
        if output_format not in ("basic", "detailed", "full"):
            return error_payload("output_format must be basic, detailed, or full")

        # Build SIMBAD script query
        script_lines = [
            "output console=off script=off",
            f'format object "{self._get_format_string(output_format)}"',
            f"query id {object_name}",
        ]

        script = "\n".join(script_lines)

        return self._execute_query(script, object_name)

    def _query_by_coordinates(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Query SIMBAD by coordinates.

        Args:
            arguments: Must contain 'ra', 'dec', and optional 'radius' parameters

        Returns:
            Dictionary containing objects near the specified coordinates
        """
        ra = arguments.get("ra")
        dec = arguments.get("dec")
        radius = arguments.get("radius", 1.0)  # Default 1 arcmin

        if ra is None or dec is None:
            return error_payload(
                "Both 'ra' and 'dec' parameters are required for query_type='coordinates'"
            )

        if (
            isinstance(ra, bool)
            or not isinstance(ra, (int, float))
            or not 0 <= ra <= 360
            or isinstance(dec, bool)
            or not isinstance(dec, (int, float))
            or not -90 <= dec <= 90
        ):
            return error_payload("ra must be 0..360 and dec must be -90..90 degrees")
        if (
            isinstance(radius, bool)
            or not isinstance(radius, (int, float))
            or not 0 < radius <= 120
        ):
            return error_payload(
                "radius must be a number from 0 (exclusive) to 120 arcmin"
            )

        output_format = arguments.get("output_format", "basic")
        if output_format not in ("basic", "detailed", "full"):
            return error_payload("output_format must be basic, detailed, or full")
        max_results = arguments.get("max_results", 10)
        offset = arguments.get("offset", 0)
        paging_error = self._validate_paging(max_results, offset)
        if paging_error:
            return paging_error

        # Build SIMBAD script query for coordinate search
        script_lines = [
            "output console=off script=off",
            f'format object "{self._get_format_string(output_format)}"',
            f"query coo {ra} {dec} radius={radius}m",
        ]

        script = "\n".join(script_lines)

        return self._execute_query(
            script,
            f"coordinates: RA={ra}, DEC={dec}, radius={radius}m",
            max_results,
            offset,
        )

    def _query_by_identifier(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Query SIMBAD by identifier pattern.

        Args:
            arguments: Must contain 'identifier' parameter

        Returns:
            Dictionary containing matching objects
        """
        identifier = arguments.get("identifier")
        if not isinstance(identifier, str) or not identifier.strip():
            return error_payload(
                "identifier parameter is required for query_type='identifier'"
            )
        identifier = identifier.strip()
        if "\n" in identifier or "\r" in identifier:
            return error_payload("identifier must not contain line breaks")

        output_format = arguments.get("output_format", "basic")
        if output_format not in ("basic", "detailed", "full"):
            return error_payload("output_format must be basic, detailed, or full")
        max_results = arguments.get("max_results", 10)
        offset = arguments.get("offset", 0)
        paging_error = self._validate_paging(max_results, offset)
        if paging_error:
            return paging_error

        # Build SIMBAD script query
        script_lines = [
            "output console=off script=off",
            f'format object "{self._get_format_string(output_format)}"',
            f"query id wildcard {identifier}",
        ]

        script = "\n".join(script_lines)

        return self._execute_query(script, identifier, max_results, offset)

    @staticmethod
    def _validate_paging(max_results: Any, offset: Any):
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= 1000
        ):
            return error_payload("max_results must be an integer from 1 to 1000")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return error_payload("offset must be a non-negative integer")
        return None

    def _get_format_string(self, output_format: str) -> str:
        """
        Get SIMBAD format string based on requested output format.

        Args:
            output_format: One of 'basic', 'detailed', or 'full'

        Returns:
            SIMBAD format string
        """
        if output_format == "basic":
            return "%IDLIST(1) | %COO(A D;ICRS) | %OTYPE"
        elif output_format == "detailed":
            return "%IDLIST(1) | %COO(A D;ICRS) | %OTYPE | %SP | %FLUXLIST(V)"
        elif output_format == "full":
            return "%IDLIST(1) | %COO(A D;ICRS;J2000) | %OTYPE | %SP | %FLUXLIST(U;B;V;R;I;J;H;K) | %PM | %PLX | %RV | %MT"
        else:
            return "%IDLIST(1) | %COO(A D;ICRS) | %OTYPE"

    def _execute_query(
        self,
        script: str,
        query_description: str,
        max_results: Optional[int] = None,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Execute a SIMBAD script query.

        Args:
            script: SIMBAD script to execute
            query_description: Description of the query for error messages
            max_results: Maximum number of results to return

        Returns:
            Dictionary containing query results or error information
        """
        response, answered_by, attempts = post_to_first_available_mirror(
            self.mirrors, {"script": script}, timeout=30
        )
        if response is None:
            return error_payload(
                "No SIMBAD host could be reached",
                query=query_description,
                mirrors_tried=attempts,
                upstream_error=(
                    "Every SIMBAD host failed. CDS reports a cybersecurity "
                    f"incident affecting its Strasbourg services; see {CDS_STATUS_URL}"
                ),
            )
        if response.status_code >= 400:
            return error_payload(
                f"SIMBAD returned HTTP {response.status_code}",
                query=query_description,
                mirrors_tried=attempts,
            )

        # Parse the response
        result_text = response.text.strip()

        error_marker = re.search(r"(?im)^::error[^\n]*\n(?P<body>[\s\S]*)", result_text)
        if error_marker:
            error_body = error_marker.group("body").strip()
            return error_payload(
                "SIMBAD script error",
                query=query_description,
                upstream_error=error_body[:1000],
            )

        # Parse the results
        lines = result_text.strip().split("\n")

        # Filter out SIMBAD metadata lines (starting with ::)
        data_lines = [line for line in lines if line and not line.startswith("::")]

        if not data_lines:
            return error_payload("No results found", query=query_description)

        # Parse results
        results = []
        for line in data_lines:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 3:
                result_dict = {
                    "main_id": parts[0],
                    "coordinates": parts[1] if len(parts) > 1 else "",
                    "object_type": parts[2] if len(parts) > 2 else "",
                }

                # Add additional fields if present
                if len(parts) > 3:
                    result_dict["spectral_type"] = parts[3]
                if len(parts) > 4:
                    result_dict["flux"] = parts[4]
                if len(parts) > 5:
                    result_dict["additional_data"] = parts[5:]

                results.append(result_dict)

        total_in_response = len(results)
        if max_results is not None:
            page = results[offset : offset + max_results]
        else:
            page = results
        next_offset = offset + len(page)
        has_more = next_offset < total_in_response

        result_data = {
            "success": True,
            "query": query_description,
            "count": len(page),
            "results": page,
        }
        answered_host = _host_of(answered_by or "")
        mirror_note = MIRROR_NOTES.get(answered_host)
        return {
            "status": "success",
            "data": result_data,
            "metadata": {
                "answered_by": answered_host,
                "mirror_note": mirror_note,
                "total_matches_in_response": total_in_response,
                "total_matches_in_response_is_exact": True,
                "returned": len(page),
                "limit": max_results,
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "response_page_complete": offset == 0
                and len(page) == total_in_response,
                "upstream_result_set_complete": None,
                "upstream_completion_note": (
                    "SIMBAD script output does not provide a total or overflow flag; "
                    "use SIMBAD_advanced_query for overflow-detectable broad queries."
                ),
            },
        }


@register_tool("SIMBADAdvancedTool")
class SIMBADAdvancedTool(BaseTool):
    """
    Advanced SIMBAD queries using TAP (Table Access Protocol) for complex queries.

    This tool allows ADQL (Astronomical Data Query Language) queries
    for more sophisticated database searches.
    """

    def __init__(
        self,
        tool_config,
        tap_url=None,
    ):
        super().__init__(tool_config)
        self.tap_url = tap_url
        self.mirrors = (tap_url,) if tap_url else SIMBAD_TAP_MIRRORS

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute an ADQL query on SIMBAD via TAP.

        Args:
            arguments: Dictionary containing 'adql_query' parameter

        Returns:
            Dictionary containing query results
        """
        adql_query = arguments.get("adql_query")
        if not isinstance(adql_query, str) or not adql_query.strip():
            return error_payload("adql_query parameter is required")
        adql_query = adql_query.strip()

        max_results = arguments.get("max_results", 100)
        output_format = arguments.get("format", "json")
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= 10000
        ):
            return error_payload("max_results must be an integer from 1 to 10000")
        if output_format not in ("json", "votable"):
            return error_payload("format must be json or votable")

        try:
            params = {
                "REQUEST": "doQuery",
                "LANG": "ADQL",
                "QUERY": adql_query,
                "FORMAT": "json" if output_format == "json" else "votable",
                "MAXREC": max_results + 1 if output_format == "json" else max_results,
            }

            response, answered_by, attempts = post_to_first_available_mirror(
                self.mirrors, params, timeout=60
            )
            if response is None:
                return error_payload(
                    "No SIMBAD TAP host could be reached",
                    query=adql_query,
                    mirrors_tried=attempts,
                    upstream_error=(
                        "Every SIMBAD TAP host failed. CDS reports a "
                        "cybersecurity incident affecting its Strasbourg "
                        f"services; see {CDS_STATUS_URL}"
                    ),
                )
            if response.status_code >= 400:
                return error_payload(
                    f"SIMBAD TAP returned HTTP {response.status_code}",
                    query=adql_query,
                    mirrors_tried=attempts,
                    upstream_error=(response.text or "").strip()[:1000],
                )
            answered_host = _host_of(answered_by or "")
            mirror_note = MIRROR_NOTES.get(answered_host)

            if output_format == "json":
                try:
                    payload = response.json()
                    if not isinstance(payload, dict) or not isinstance(
                        payload.get("data"), list
                    ):
                        return error_payload(
                            "SIMBAD TAP returned an unexpected JSON payload",
                            query=adql_query,
                        )
                    rows = payload["data"]
                    has_more = len(rows) > max_results
                    payload = dict(payload)
                    payload["data"] = rows[:max_results]
                    result_data = {
                        "success": True,
                        "query": adql_query,
                        "results": payload,
                    }
                    return {
                        "status": "success",
                        "data": result_data,
                        "metadata": {
                            "answered_by": answered_host,
                            "mirror_note": mirror_note,
                            "returned": len(payload["data"]),
                            "limit": max_results,
                            "has_more": has_more,
                            "result_set_complete": not has_more,
                            "overflow_detection": "MAXREC_plus_one_probe",
                        },
                    }
                except ValueError:
                    return error_payload(
                        "SIMBAD TAP returned invalid JSON", query=adql_query
                    )
            else:
                has_more = bool(
                    re.search(
                        r"<INFO\b[^>]*\bname=[\"']QUERY_STATUS[\"'][^>]*\bvalue=[\"']OVERFLOW[\"']",
                        response.text,
                        re.IGNORECASE,
                    )
                )
                result_data = {
                    "success": True,
                    "query": adql_query,
                    "results": response.text,
                }
                return {
                    "status": "success",
                    "data": result_data,
                    "metadata": {
                        "answered_by": answered_host,
                        "mirror_note": mirror_note,
                        "limit": max_results,
                        "has_more": has_more,
                        "result_set_complete": not has_more,
                        "overflow_detection": "VOTable_QUERY_STATUS",
                    },
                }

        except requests.Timeout:
            return error_payload("TAP query timed out", query=adql_query)
        except requests.RequestException as e:
            return error_payload(
                f"Network error executing TAP query: {str(e)}", query=adql_query
            )
