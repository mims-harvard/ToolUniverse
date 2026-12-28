# ucsc_genome_tool.py
"""
UCSC Genome Browser REST API tool for ToolUniverse.

The UCSC Genome Browser provides access to genome assemblies, gene annotations,
regulatory elements, conservation scores, and hundreds of other tracks for
220+ organisms. The API enables genomic search, DNA sequence retrieval,
and annotation track data access.

API: https://api.genome.ucsc.edu
No authentication required. Rate limit: ~1 request/second recommended.
"""

import re
import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .http_utils import quote_value
from .tool_registry import register_tool

UCSC_BASE_URL = "https://api.genome.ucsc.edu"

_REGION_RE = re.compile(
    r"^\s*(?P<chrom>[\w.\-]+)\s*:\s*(?P<start>[\d,]+)\s*(?:-|\.\.)\s*(?P<end>[\d,]+)\s*$"
)


def _region_to_half_open(region: str) -> Dict[str, Any]:
    """Parse a written locus into the 0-based half-open coordinates UCSC wants.

    A locus written ``chr14:89000000-89000100`` — the form used by the UCSC
    browser, IGV, ``samtools faidx`` and papers — is **1-based inclusive** and
    spans ``end - start + 1`` bases. The REST API takes 0-based half-open
    coordinates, so the start must be decremented. Passing the written numbers
    through unconverted silently drops the first base and returns a sequence
    one short: the right length to look correct and the wrong sequence.
    """
    match = _REGION_RE.match(region or "")
    if not match:
        raise ValueError(
            f"Could not parse region '{region}'. Expected 'chrom:start-end', "
            "e.g. 'chr14:89000000-89000100'."
        )
    start_1based = int(match.group("start").replace(",", ""))
    end_1based = int(match.group("end").replace(",", ""))
    if start_1based < 1:
        raise ValueError(f"1-based start must be >= 1, got {start_1based}")
    if end_1based < start_1based:
        raise ValueError(
            f"end ({end_1based}) must be >= start ({start_1based}) in a 1-based region"
        )
    return {
        "chrom": match.group("chrom"),
        "start": start_1based - 1,
        "end": end_1based,
    }


@register_tool("UCSCGenomeTool")
class UCSCGenomeTool(BaseTool):
    """
    Tool for querying the UCSC Genome Browser REST API.

    Provides genomic search, DNA sequence retrieval, and annotation
    track data for 220+ genome assemblies (hg38, mm39, etc.).

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "search"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the UCSC Genome Browser API call."""
        try:
            return self._dispatch(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"UCSC Genome Browser API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to UCSC Genome Browser API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"UCSC Genome Browser API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying UCSC Genome Browser: {str(e)}",
            }

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint based on config."""
        if self.endpoint_type == "search":
            return self._search(arguments)
        elif self.endpoint_type == "get_sequence":
            return self._get_sequence(arguments)
        elif self.endpoint_type == "get_track":
            return self._get_track(arguments)
        elif self.endpoint_type == "list_tracks":
            return self._list_tracks(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown endpoint_type: {self.endpoint_type}",
            }

    def _list_tracks(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List annotation tracks for a genome, or the column schema of a track.

        With only ``genome`` set, returns every available track (leaf tracks
        only) with shortLabel/type/longLabel/parent so callers can discover
        valid track names for UCSC_get_track. When ``track`` is also provided,
        returns that track's column schema (name/sqlType/jsonType/description)
        from the list/schema endpoint.
        """
        genome = arguments.get("genome", "")
        track = arguments.get("track")
        name_filter = arguments.get("name_filter")
        max_tracks = arguments.get("max_tracks", 500)
        offset = arguments.get("offset", 0)

        if not genome:
            return {
                "status": "error",
                "error": "genome parameter is required (e.g., 'hg38', 'mm39').",
            }

        # Schema mode: a specific track's column definitions.
        if track:
            url = f"{UCSC_BASE_URL}/list/schema?genome={genome};track={track}"
            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()
            raw = response.json()

            column_types = raw.get("columnTypes", [])
            if not isinstance(column_types, list):
                column_types = []

            result = {
                "genome": genome,
                "track": track,
                "track_type": raw.get("type"),
                "short_label": raw.get("shortLabel"),
                "long_label": raw.get("longLabel"),
                "column_count": len(column_types),
                "columns": column_types,
            }
            return {
                "status": "success",
                "data": result,
                "metadata": {
                    "source": "UCSC Genome Browser",
                    "query": f"{genome}:{track}",
                    "endpoint": "list/schema",
                },
            }

        # Listing mode: all leaf tracks for the genome.
        url = f"{UCSC_BASE_URL}/list/tracks?genome={genome};trackLeavesOnly=1"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        track_dict = raw.get(genome, {})
        if not isinstance(track_dict, dict):
            track_dict = {}

        try:
            max_tracks = int(max_tracks)
        except (TypeError, ValueError):
            max_tracks = 500
        if max_tracks <= 0:
            max_tracks = 500
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0

        nf = (
            name_filter.lower()
            if isinstance(name_filter, str) and name_filter
            else None
        )

        tracks = []
        for name, info in track_dict.items():
            if not isinstance(info, dict):
                info = {}
            short_label = info.get("shortLabel", "")
            long_label = info.get("longLabel", "")
            if nf and (
                nf not in name.lower()
                and nf not in str(short_label).lower()
                and nf not in str(long_label).lower()
            ):
                continue
            tracks.append(
                {
                    "track": name,
                    "type": info.get("type"),
                    "short_label": short_label,
                    "long_label": long_label,
                    "parent": info.get("parent"),
                    "group": info.get("group"),
                }
            )

        total_matched = len(tracks)
        track_page = tracks[offset : offset + max_tracks]
        has_more = offset + len(track_page) < total_matched
        result = {
            "genome": genome,
            "name_filter": name_filter,
            "track_count": total_matched,
            "returned_count": len(track_page),
            "offset": offset,
            "limit": max_tracks,
            "has_more": has_more,
            "next_offset": offset + len(track_page) if has_more else None,
            "tracks": track_page,
        }
        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "UCSC Genome Browser",
                "query": genome,
                "endpoint": "list/tracks",
            },
        }

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search UCSC Genome Browser for genes, transcripts, or features."""
        search_term = arguments.get("search_term", "")
        genome = arguments.get("genome", "hg38")

        if not search_term:
            return {
                "status": "error",
                "error": "search_term parameter is required (e.g., 'TP53', 'BRCA1')",
            }

        try:
            limit = min(max(1, int(arguments.get("limit", 50))), 1000)
        except (TypeError, ValueError):
            limit = 50
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        url = (
            f"{UCSC_BASE_URL}/search?search={quote_value(search_term)};genome={genome}"
        )
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        # Extract position matches
        matches = []
        position_matches = raw.get("positionMatches", [])
        for track_match in position_matches:
            track_name = track_match.get("trackName", "")
            track_desc = track_match.get("description", "")
            for m in track_match.get("matches", []):
                matches.append(
                    {
                        "track": track_name,
                        "track_description": track_desc,
                        "position": m.get("position", ""),
                        "name": m.get("posName", None),
                        "transcript_id": m.get("hgFindMatches", None),
                        # What the match IS -- "cellular tumor antigen p53
                        # isoform a", "anoctamin 9". The row already carried
                        # `track_description`, which is the TRACK's
                        # description ("MANE Select"), so a caller reading
                        # the row had a field called description that never
                        # said what the hit was, and no reason to suspect a
                        # second one existed.
                        "description": m.get("description", None),
                        # Whether this is the canonical transcript, which is
                        # how you pick one of several hits for a gene.
                        "canonical": m.get("canonical", None),
                    }
                )

        total_matches = len(matches)
        match_page = matches[offset : offset + limit]
        has_more = offset + len(match_page) < total_matches
        result = {
            "genome": genome,
            "search_term": search_term,
            "match_count": len(match_page),
            "total_matches": total_matches,
            "returned_count": len(match_page),
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(match_page) if has_more else None,
            "matches": match_page,
        }

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "UCSC Genome Browser",
                "query": search_term,
                "endpoint": "search",
            },
        }

    def _get_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get DNA sequence for a specified genomic region.

        Accepts either a written locus via ``region`` (1-based inclusive, the
        form you can paste straight from a browser or paper) or explicit
        ``chrom``/``start``/``end``. For the explicit form, ``coordinate_system``
        states which convention the numbers are in; it defaults to the 0-based
        half-open convention the UCSC API itself uses, so existing callers are
        unaffected.
        """
        genome = arguments.get("genome", "")
        if not genome:
            return {"status": "error", "error": "genome parameter is required"}

        region = arguments.get("region") or ""
        coord_system = str(arguments.get("coordinate_system") or "0-based").lower()

        if region:
            try:
                parsed = _region_to_half_open(region)
            except ValueError as exc:
                return {"status": "error", "error": str(exc)}
            chrom, start, end = parsed["chrom"], parsed["start"], parsed["end"]
        else:
            chrom = arguments.get("chrom", "")
            start = arguments.get("start", None)
            end = arguments.get("end", None)

            if not chrom or start is None or end is None:
                return {
                    "status": "error",
                    "error": (
                        "Provide either 'region' (e.g. 'chr14:89000000-89000100') "
                        "or all of 'chrom', 'start' and 'end'."
                    ),
                }

            if coord_system in ("1-based", "1based", "1"):
                # Written/inclusive coordinates: shift the start into half-open space.
                if start < 1:
                    return {
                        "status": "error",
                        "error": f"1-based start must be >= 1, got {start}",
                    }
                if end < start:
                    return {
                        "status": "error",
                        "error": (
                            f"end ({end}) must be >= start ({start}) "
                            "in 1-based coordinates"
                        ),
                    }
                start = start - 1
            elif coord_system in ("0-based", "0based", "0"):
                if end <= start:
                    return {
                        "status": "error",
                        "error": (
                            f"end ({end}) must be greater than start ({start}) "
                            "in 0-based half-open coordinates"
                        ),
                    }
            else:
                return {
                    "status": "error",
                    "error": (
                        f"Unknown coordinate_system '{coord_system}'. "
                        "Use '1-based' (inclusive) or '0-based' (half-open)."
                    ),
                }

        if end - start > 100000:
            return {
                "status": "error",
                "error": "Maximum sequence length is 100,000 bp. Please reduce the range.",
            }

        url = f"{UCSC_BASE_URL}/getData/sequence?genome={genome};chrom={chrom};start={start};end={end}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        dna = raw.get("dna", "")

        # Echo both conventions: a convention mix-up shows up here as a region
        # that does not match what the caller intended, instead of silently
        # yielding a sequence shifted by one base.
        region_1based = f"{chrom}:{start + 1}-{end}"

        result = {
            "genome": genome,
            "chrom": chrom,
            "region_1based": region_1based,
            "start_0based": start,
            "end": end,
            "requested_length": end - start,
            "length": len(dna),
            "dna": dna,
        }

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "UCSC Genome Browser",
                "query": f"{genome}:{region_1based}",
                "coordinate_note": (
                    "region_1based is inclusive on both ends (browser/IGV style); "
                    "start_0based/end are half-open (UCSC API style)."
                ),
                "endpoint": "getData/sequence",
            },
        }

    def _get_track(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get annotation track data for a specified genomic region."""
        genome = arguments.get("genome", "")
        track = arguments.get("track", "")
        chrom = arguments.get("chrom", "")
        start = arguments.get("start", None)
        end = arguments.get("end", None)
        max_items = arguments.get("maxItemsOutput", 100)

        if not genome or not track or not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "genome, track, chrom, start, and end parameters are all required",
            }

        url = (
            f"{UCSC_BASE_URL}/getData/track?genome={genome};track={track};"
            f"chrom={chrom};start={start};end={end}"
        )
        if max_items:
            url += f";maxItemsOutput={max_items}"

        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        # Track data is keyed by the track name
        track_type = raw.get("trackType", None)
        items = raw.get(track, [])
        if not isinstance(items, list):
            items = [items] if items else []

        result = {
            "genome": genome,
            "track": track,
            "track_type": track_type,
            "chrom": chrom,
            "start": start,
            "end": end,
            "item_count": len(items),
            "items_returned": raw.get("itemsReturned", len(items)),
            "max_items_limit_reached": bool(raw.get("maxItemsLimit", False)),
            "truncated": bool(raw.get("maxItemsLimit", False)),
            "items": items,
        }

        if result["truncated"]:
            result["truncation_note"] = (
                "UCSC reported maxItemsLimit=true, so additional track items exist but "
                "the API provides no continuation cursor. Increase maxItemsOutput or split "
                "the genomic interval into smaller non-overlapping regions."
            )

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "UCSC Genome Browser",
                "query": f"{genome}:{track}:{chrom}:{start}-{end}",
                "endpoint": "getData/track",
            },
        }
