"""
NIAGADS Open Access API tool for ToolUniverse.

NIAGADS (the National Institute on Aging Genetics of Alzheimer's Disease Data
Storage Site, University of Pennsylvania) publishes gene and variant
annotation together with genome-wide association results for Alzheimer's
disease and related dementias (AD/ADRD), all on GRCh38.

API: https://api.niagads.org (OpenAPI: https://api.niagads.org/openapi.json)
No authentication required. Limit: 120 requests per minute per IP address.
"""

import re
import urllib.parse
from collections import Counter
from typing import Any

import requests

from .base_tool import BaseTool
from .http_utils import attempts_note, request_with_retry
from .identifier_spelling import without_ensembl_version
from .tool_registry import register_tool

NIAGADS_BASE = "https://api.niagads.org/api"
CITATION = (
    "Cite NIAGADS (Kuzma et al. 2025, https://doi.org/10.1002/alz.70255), the API "
    "(https://api.niagads.org) with the date of access, and the study behind each "
    "track; NIAGADS_get_tracks returns its accession, attribution and PubMed ID."
)

# The API documents "less than 100,000 bp" and answers a bare HTTP 500 at
# exactly 100,000 (chr19:44850000-44949999), so the span is checked here.
MAX_REGION_SPAN = 99_999
MAX_FLANK = 1_000_000
MAX_TRACKS = 50
# Every query measured fits on one upstream page (1,182 rows for APOE with a
# 1 Mb flank). Follow further pages if they appear, but not without bound.
MAX_UPSTREAM_PAGES = 5

_CHROMOSOME = r"(?:chr)?([1-9]|1\d|2[0-2]|X|Y|M|MT)"
_REGION_RE = re.compile(rf"^{_CHROMOSOME}:(\d+)-(\d+)$", re.IGNORECASE)
_RSID_RE = re.compile(r"^rs\d+$", re.IGNORECASE)
_POSITIONAL_RE = re.compile(
    rf"^{_CHROMOSOME}[:-](\d+)[:-]([ACGTN]+)[:-]([ACGTN]+)$", re.IGNORECASE
)
_GENE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_TRACK_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class _InvalidArgument(ValueError):
    """An argument that cannot be answered; the message tells the caller why."""


def _chromosome(value: str) -> str:
    value = value.upper()
    return "M" if value == "MT" else value


def _text(arguments: dict[str, Any], name: str, example: str) -> str:
    value = arguments.get(name)
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise _InvalidArgument(f"'{name}' is required, e.g. {example}.")
    return value


def _integer(
    arguments: dict[str, Any],
    name: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = arguments.get(name)
    if value is None:
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise _InvalidArgument(f"'{name}' must be an integer.") from None
    if number < minimum or (maximum is not None and number > maximum):
        limits = f"at least {minimum}"
        if maximum is not None:
            limits = f"between {minimum} and {maximum}"
        raise _InvalidArgument(f"'{name}' must be {limits}.")
    return number


def _window(arguments: dict[str, Any]) -> tuple[int, int]:
    limit = _integer(arguments, "limit", 50, 1, 1000)
    return limit, _integer(arguments, "offset", 0, 0)


def _gene(arguments: dict[str, Any]) -> str:
    gene = without_ensembl_version(_text(arguments, "gene", "'APOE'"))
    if gene.isdigit() or not _GENE_RE.match(gene):
        raise _InvalidArgument(
            f"'{gene}' is not a gene symbol or Ensembl gene ID. Use e.g. 'APOE' "
            "or 'ENSG00000130203'; Entrez IDs are not accepted."
        )
    return gene


def _variant(arguments: dict[str, Any]) -> str:
    variant = _text(arguments, "variant", "'rs429358'")
    if _RSID_RE.match(variant):
        return variant.lower()
    match = _POSITIONAL_RE.match(variant)
    if match:
        chromosome, position, ref, alt = match.groups()
        return f"{_chromosome(chromosome)}:{position}:{ref.upper()}:{alt.upper()}"
    raise _InvalidArgument(
        f"'{variant}' is not a supported variant. Use an rsID ('rs429358') or "
        "GRCh38 chromosome:position:ref:alt ('19:44908684:T:C')."
    )


def _region(arguments: dict[str, Any]) -> str:
    region = _text(arguments, "region", "'chr19:44905791-44909393'").replace(",", "")
    match = _REGION_RE.match(region)
    if not match:
        raise _InvalidArgument(
            f"'{region}' is not a region. Use GRCh38 chromosome:start-end, e.g. "
            "'chr19:44905791-44909393'."
        )
    start, end = int(match.group(2)), int(match.group(3))
    if start < 1 or end < start:
        raise _InvalidArgument("The region needs 1 <= start <= end.")
    span = end - start + 1
    if span > MAX_REGION_SPAN:
        raise _InvalidArgument(
            f"The region spans {span:,} bp; NIAGADS accepts less than 100,000 bp. "
            "Split it into smaller regions."
        )
    return f"{_chromosome(match.group(1))}:{start}-{end}"


@register_tool("NIAGADSTool")
class NIAGADSTool(BaseTool):
    """
    Tool for querying Alzheimer's disease genetics from NIAGADS.

    Provides access to:
    - Gene records, including Alzheimer's evidence tiers curated by the ADSP
    - Variant records (consequence, CADD, allele frequencies)
    - AD/ADRD association results for a gene, a variant or a region
    - Track metadata: the study, cohort and sample sizes behind a result

    No authentication required.
    """

    def __init__(self, tool_config: dict[str, Any]):
        super().__init__(tool_config)
        # The API's own proxy gives up at 60 s; wait just longer than that so
        # the caller hears its answer instead of a client-side timeout.
        self.timeout = tool_config.get("timeout", 65)
        self.operation = tool_config.get("fields", {}).get("operation", "")

    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute the NIAGADS API call."""
        operations = {
            "gene": self._get_gene,
            "variant": self._get_variant,
            "gene_associations": self._get_gene_associations,
            "variant_associations": self._get_variant_associations,
            "region_associations": self._get_region_associations,
            "tracks": self._get_tracks,
        }
        operation = operations.get(self.operation)
        if operation is None:
            return self._error(f"Unknown operation: {self.operation}")
        try:
            return operation(arguments or {})
        except _InvalidArgument as e:
            return self._error(str(e))
        except requests.exceptions.Timeout as e:
            note = attempts_note(e)
            return self._error(
                f"NIAGADS did not answer within {self.timeout}s"
                f"{f' ({note})' if note else ''}."
            )
        except requests.exceptions.ConnectionError:
            return self._error("Could not connect to the NIAGADS API.")
        except requests.exceptions.HTTPError as e:
            return self._error(self._describe_http_error(e.response))
        except (KeyError, TypeError, ValueError, AttributeError):
            return self._error("NIAGADS returned a response in an unexpected format.")
        except requests.exceptions.RequestException as e:
            return self._error(f"NIAGADS request failed: {type(e).__name__}.")

    @staticmethod
    def _error(message: str) -> dict[str, Any]:
        return {"status": "error", "error": message}

    @staticmethod
    def _describe_http_error(response: requests.Response) -> str:
        """Explain a failure without quoting the body.

        NIAGADS error bodies carry SQL and stack traces, and an rsID it does
        not hold is answered with HTTP 500 rather than 404, so a 500 can mean
        either "no such record" or "the service failed".
        """
        status = response.status_code
        if status == 404:
            return "NIAGADS has no record for this identifier (HTTP 404)."
        if status == 429:
            wait = response.headers.get("Retry-After")
            hint = f" Retry after {wait}s." if wait else ""
            return f"NIAGADS rate limit reached (120 requests/minute).{hint}"
        if status == 500:
            return (
                "NIAGADS answered HTTP 500. It does this for identifiers it does "
                "not hold (unknown rsIDs, GRCh37 positions, ref and alt swapped) "
                "as well as for internal failures. Check the identifier; do not "
                "read this as evidence that there is no association."
            )
        return f"NIAGADS answered HTTP {status}."

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = request_with_retry(
            requests,
            "GET",
            f"{NIAGADS_BASE}{path}",
            params=params,
            headers={"Accept": "application/json"},
            timeout=self.timeout,
            # 500 is how the API answers bad input, and 502 follows a full 60 s
            # wait, so repeating either only delays the same answer.
            retry_statuses=(429, 503),
            # A timed-out request is repeated too, at up to 65 s each.
            max_attempts=2,
        )
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _metadata(**extra: Any) -> dict[str, Any]:
        return {
            "source": "NIAGADS Open Access API",
            "genome_build": "GRCh38",
            "citation": CITATION,
            **extra,
        }

    def _get_records(self, kind: str, identifier: str) -> list[dict[str, Any]]:
        quoted = urllib.parse.quote(identifier, safe=":")
        return self._get(f"/record/{kind}/{quoted}")["data"]

    def _get_variant_records(self, variant: str) -> list[dict[str, Any]]:
        """One record per alternate allele: rs328 has two, rs334 three."""
        try:
            records = self._get_records("variant", variant)
        except requests.exceptions.HTTPError as e:
            self._explain_sex_or_mt_position(variant, e)
            raise
        if not records:
            raise _InvalidArgument(f"NIAGADS has no variant record for '{variant}'.")
        return records

    @staticmethod
    def _explain_sex_or_mt_position(
        variant: str, error: requests.exceptions.HTTPError
    ) -> None:
        """NIAGADS answers 500 for every X, Y or MT variant given by position."""
        chromosome, _, rest = variant.partition(":")
        if error.response.status_code == 500 and chromosome in ("X", "Y", "M"):
            position = rest.split(":")[0]
            raise _InvalidArgument(
                "NIAGADS answered HTTP 500. It does this for variants on X, Y and "
                "MT given by position, even ones it holds. Use the rsID, or "
                "NIAGADS_get_region_associations with region "
                f"'{chromosome}:{position}-{position}'."
            ) from None

    def _find_gene(self, gene: str) -> dict[str, Any]:
        """The one record meant by a symbol, alias or Ensembl gene ID.

        NIAGADS also matches aliases and returns every gene that has one, in no
        useful order: 'CAP1' gives PRSS8 before CAP1, and its association
        endpoint then answers for PRSS8 alone. For a gene it does not know, that
        endpoint answers 200 with no rows, so the gene is looked up first.
        """
        records = self._get_records("gene", gene)
        if not records:
            raise _InvalidArgument(f"NIAGADS has no gene record for '{gene}'.")
        if len(records) > 1:
            exact = [
                record
                for record in records
                if (record.get("gene_symbol") or "").upper() == gene.upper()
            ]
            if len(exact) != 1:
                names = ", ".join(
                    f"{r.get('gene_symbol')} ({r['id']})" for r in records
                )
                raise _InvalidArgument(
                    f"'{gene}' is a name of {len(records)} genes: {names}. "
                    "Ask for one of them."
                )
            records = exact
        return records[0]

    def _get_gene(self, arguments: dict[str, Any]) -> dict[str, Any]:
        record = self._find_gene(_gene(arguments))
        return {"status": "success", "data": record, "metadata": self._metadata()}

    def _get_variant(self, arguments: dict[str, Any]) -> dict[str, Any]:
        records = self._get_variant_records(_variant(arguments))

        # rs429358 has 42 consequence rows, most of a 27 kB record. The most
        # severe one is reported separately, so the rest are opt-in.
        omitted: Counter[str] = Counter()
        if not arguments.get("include_all_consequences"):
            for record in records:
                annotation = record.get("functional_annotation") or {}
                consequences = annotation.pop("predicted_consequences", None) or {}
                omitted.update(
                    {k: len(rows) for k, rows in consequences.items() if rows}
                )
        return {
            "status": "success",
            "data": {"variants": records, "count": len(records)},
            "metadata": self._metadata(omitted_consequences=dict(omitted)),
        }

    def _get_gene_associations(self, arguments: dict[str, Any]) -> dict[str, Any]:
        gene = _gene(arguments)
        flank = _integer(arguments, "flank", 0, 0, MAX_FLANK)
        _window(arguments)  # refuse a bad value before the first request
        record = self._find_gene(gene)
        result = self._associations("gene", record["id"], arguments, {"flank": flank})
        result["data"]["query"]["gene_symbol"] = record.get("gene_symbol")
        return result

    def _get_variant_associations(self, arguments: dict[str, Any]) -> dict[str, Any]:
        variant = _variant(arguments)
        try:
            result = self._associations("variant", variant, arguments, {})
        except requests.exceptions.HTTPError as e:
            self._explain_sex_or_mt_position(variant, e)
            raise
        if not result["data"]["total_count"]:
            # A variant NIAGADS does not hold is also answered with no rows.
            self._get_variant_records(variant)
        return result

    def _get_region_associations(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._associations("region", _region(arguments), arguments, {})

    def _fetch_associations(
        self, path: str, params: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], int]:
        """Return every association row and the total NIAGADS reports."""
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            body = self._get(path, {**params, "page": page})
            rows.extend(body["data"])
            pagination = body["pagination"]
            last = min(pagination["total_pages"], MAX_UPSTREAM_PAGES)
            if page >= last:
                return rows, pagination["total_records"]
            page += 1

    def _associations(
        self,
        kind: str,
        identifier: str,
        arguments: dict[str, Any],
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Association rows for one feature, most significant first.

        NIAGADS orders rows by track and position, so a cut at `limit` would
        otherwise drop the strongest signals along with the weakest.
        """
        limit, offset = _window(arguments)
        quoted = urllib.parse.quote(identifier, safe=":")
        rows, total = self._fetch_associations(
            f"/record/{kind}/{quoted}/associations", params
        )

        # Traits describe the track, not the row (checked on 18 tracks), so
        # state them once per track.
        traits = {row["track"]: row.get("traits") for row in rows}
        counts = Counter(row["track"] for row in rows)
        rows.sort(key=lambda row: row["neg_log10_pvalue"], reverse=True)
        shown = [
            {key: value for key, value in row.items() if key != "traits"}
            for row in rows[offset : offset + limit]
        ]
        has_more = offset + len(shown) < len(rows)

        data = {
            "query": {kind: identifier, **params},
            "associations": shown,
            "tracks": [
                {"track": track, "num_associations": count, "traits": traits[track]}
                for track, count in counts.most_common()
            ],
            "total_count": total,
            "returned_count": len(shown),
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(shown) if has_more else None,
        }
        # The p <= 0.001 floor is undocumented: it held for all 2,590 rows
        # measured across ten Alzheimer's loci. So is the coverage: some 20 loci gave
        # 20 tracks from NG00161, NG00165 and NG00166 (December 2026) and no row
        # inside CLU, one of the best known loci of the large GWAS.
        metadata = self._metadata(
            note=(
                "NIAGADS returns only associations with p <= 0.001, so a variant "
                "missing here may have been tested and fallen above that. It "
                "serves few studies, not the largest published meta-analyses, so "
                "even a known Alzheimer's locus can be absent. A very rare variant "
                "in a small study can have a tiny but unreliable p-value: check "
                "the allele frequency (NIAGADS_get_variant) and the sample size "
                "(NIAGADS_get_tracks) of a top result. "
                "effect_direction is for test_allele; effect sizes are not "
                "provided. Traits differ by track: some measure resilience to "
                "Alzheimer's pathology rather than disease risk, so check each "
                "track's traits before reading a direction as risk."
            ),
        )
        if len(rows) < total:
            metadata["incomplete"] = (
                f"Only the first {len(rows)} of {total} rows were retrieved and "
                "ranked. Narrow the query to see the rest."
            )
        return {"status": "success", "data": data, "metadata": metadata}

    def _get_tracks(self, arguments: dict[str, Any]) -> dict[str, Any]:
        requested = arguments.get("track_ids")
        if isinstance(requested, str):
            requested = requested.split(",")
        if not isinstance(requested, list):
            requested = []
        # dict.fromkeys removes repeats and keeps the caller's order.
        track_ids = list(dict.fromkeys(str(t).strip() for t in requested))
        track_ids = [track_id for track_id in track_ids if track_id]
        if not track_ids:
            raise _InvalidArgument(
                "'track_ids' is required, e.g. ['NG00166_0472B88D_STD_OA']."
            )
        if len(track_ids) > MAX_TRACKS:
            raise _InvalidArgument(f"Ask for at most {MAX_TRACKS} tracks at a time.")
        invalid = [t for t in track_ids if not _TRACK_RE.match(t)]
        if invalid:
            raise _InvalidArgument(f"Not track IDs: {', '.join(invalid)}.")

        found = self._get("/record/track", {"ids": ",".join(track_ids)})["data"]
        tracks = [record for t in track_ids for record in found.get(t) or []]
        missing = [t for t in track_ids if not found.get(t)]
        if not tracks:
            return self._error(f"NIAGADS has no track named {', '.join(missing)}.")
        return {
            "status": "success",
            "data": {"tracks": tracks, "not_found": missing},
            "metadata": self._metadata(),
        }
