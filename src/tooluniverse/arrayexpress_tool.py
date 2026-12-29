"""
ArrayExpress Database Tool (Original Source)

This tool provides access to the ORIGINAL ArrayExpress database for functional
genomics experiments including microarray and RNA-seq data.

ArrayExpress is the authoritative source for functional genomics data. While the
underlying infrastructure has migrated to BioStudies, this tool specifically
accesses the ArrayExpress collection, maintaining the original ArrayExpress
interface and data structure.
"""

import re
import requests
from typing import Any, Dict, Optional, Sequence, Tuple
from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, find_species, species_params
from .tool_registry import register_tool


# EBI's own taxonomy service, which holds the former names of a renamed species.
ENA_TAXONOMY_URL = "https://www.ebi.ac.uk/ena/taxonomy/rest/any-name"

# A study keeps the organism name of its own submission, so a species renamed
# since is filed under both. These are the species of ToolUniverse's own table
# that have a former name with studies of its own; measured in the arrayexpress
# collection on 2026-12-27, the other 25 names have none. Species outside the
# table are looked up in ENA taxonomy instead, which is why this stays short.
_ALSO_FILED_AS = {
    "Canis lupus familiaris": ("Canis familiaris",),  # 184 and 25
    "Xenopus tropicalis": ("Silurana tropicalis",),  # 19 and 36
}


def _clean(text: Any) -> str:
    """One line of plain words: the query language reads quotes and backslashes."""
    return " ".join(str(text).replace('"', " ").replace("\\", " ").split())


def _all_words(text: Any) -> str:
    """BioStudies joins plain words with OR; this asks for all of them."""
    words = _clean(text).split()
    return "({})".format(" AND ".join(f'"{word}"' for word in words))


def _bracketed(name: str) -> Tuple[str, ...]:
    """``'[Candida] auris'``, the spelling NCBI writes for a moved genus.

    Two of the studies of Candidozyma auris are filed under it; EBI's taxonomy
    service lists the plain 'Candida auris' only. It is written for a species
    known to have been renamed, so the query of one that never was is unchanged.
    """
    genus, _, rest = name.partition(" ")
    return (f"[{genus}] {rest}",) if rest else ()


def _spellings(name: str) -> Tuple[str, ...]:
    """A name of a renamed species and its bracketed form."""
    return (name, *_bracketed(name))


def _filed_under(species: Any, also: Sequence[str] = ()) -> str:
    """The query for experiments whose organism is ``species``."""
    names, seen = [], set()
    for name in [_clean(species), *(_clean(one) for one in also)]:
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return "({})".format(" OR ".join(f'organism:"{n}"' for n in names))


def _identifiers(qualifier: Dict[str, Any]) -> Tuple[str, ...]:
    """The samples a table row stands for, from one of its qualifiers.

    BioStudies names them only as the qualifier the web page links with: a
    ``search`` qualifier holds the row's raw data files as a quoted search
    expression (``"a.txt" OR "b.txt"``), a ``url`` qualifier the ENA sample
    accessions as the tail of a browser link. Both are unpacked into plain
    identifiers; any other qualifier is a term reference, not a sample.
    """
    name = (qualifier.get("name") or "").lower()
    value = str(qualifier.get("value") or "").strip()
    if not value:
        return ()
    if name == "search":
        parts = [part.strip().strip('"') for part in value.split(" OR ")]
        return tuple(part for part in parts if part)
    if name == "url":
        head, sep, tail = value.rpartition("/")
        if sep and "," in tail:
            return tuple(part.strip() for part in tail.split(",") if part.strip())
        return (value,)
    return ()


def _leading_name(text: str) -> Optional[str]:
    """``'Clostridium difficile'`` from ``'Clostridium difficile (Hall ...) 1938'``.

    A taxonomy name carries its authority, and sometimes a rank below species.
    Only the leading run of a capitalised genus and lowercase words is a name a
    study can be filed under; everything from the first other word is dropped.
    """
    words = []
    for word in text.replace('"', " ").split():
        pattern = r"[A-Z][a-z-]+" if not words else r"[a-z-]+"
        if not re.fullmatch(pattern, word):
            break
        words.append(word)
    return " ".join(words) if len(words) > 1 else None


@register_tool("ArrayExpressRESTTool")
class ArrayExpressRESTTool(BaseTool):
    """
    ArrayExpress REST API tool - Original ArrayExpress Database.

    Accesses the official ArrayExpress functional genomics database.
    ArrayExpress is the authoritative source for gene expression data,
    microarray experiments, and RNA-seq studies from EBI.

    The database infrastructure uses BioStudies backend for improved
    performance and integration, but this tool specifically queries
    the ArrayExpress collection to maintain the original data source.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        # ArrayExpress collection via BioStudies API
        # This IS the original ArrayExpress - just modern infrastructure
        self.base_url = "https://www.ebi.ac.uk/biostudies/api/v1"
        self.collection = "arrayexpress"  # Original ArrayExpress data
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "ToolUniverse/ArrayExpress/1.0",
            }
        )
        self.timeout = 30

    def _build_url(self, args: Dict[str, Any]) -> str:
        """Build URL from endpoint template and arguments (BioStudies API)"""
        tool_name = self.tool_config.get("name", "")

        if tool_name == "arrayexpress_search_experiments":
            return f"{self.base_url}/search"

        elif tool_name == "arrayexpress_get_experiment":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        elif tool_name == "arrayexpress_get_experiment_files":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        elif tool_name == "arrayexpress_get_experiment_samples":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        return f"{self.base_url}/search"

    def _also_filed_as(self, species: Any) -> Tuple[Tuple[str, ...], Optional[str]]:
        """The former names of ``species``, and what to tell the caller.

        BioStudies expands no synonym of its own: ``expandedSynonyms`` came back
        empty for every renamed species measured, so asking for one name alone
        loses the studies filed under the others. For a species of our own table
        the former names are known (``_ALSO_FILED_AS``) and no request is made.
        For any other, EBI's own taxonomy service is asked. Only names ending in
        the epithet asked for are taken, so a renamed genus is followed while a
        different species that shares a nomenclatural history is not, and a
        common name ('axolotl'), which names no epithet, adds nothing.
        """
        name = _clean(species)
        if find_species(name) is not None:
            known = _ALSO_FILED_AS.get(name, ())
            return tuple(s for one in known for s in _spellings(one)), None
        outside = f"species={species!r} is outside ToolUniverse's own species table. "
        try:
            response = self.session.get(
                f"{ENA_TAXONOMY_URL}/{requests.utils.quote(name)}",
                timeout=self.timeout,
            )
            response.raise_for_status()
            records = response.json()
            if not isinstance(records, list):
                raise ValueError("not a list of taxa")
        except Exception as exc:  # the search itself must still be answered
            return (), (
                outside + "EBI's taxonomy service, which holds the former names "
                f"of a renamed species, did not answer ({str(exc)[:120]}), so the "
                f"organism filter asked for {name!r} alone and any study filed "
                "under a former name of it is missing from this count."
            )
        epithet = name.split()[-1].lower()
        also = []
        for record in records:
            if not isinstance(record, dict):
                continue
            for other in [
                record.get("scientificName") or "",
                *(record.get("otherNames") or []),
            ]:
                candidate = _leading_name(re.sub(r":[a-z ]+$", "", str(other)))
                if (
                    candidate
                    and candidate.split()[-1].lower() == epithet
                    and candidate.lower() != name.lower()
                    and candidate not in also
                ):
                    also.append(candidate)
        if not also:
            return (), (
                outside + "EBI's taxonomy service gives it no former name, so the "
                f"organism filter asked for {name!r} alone; a study filed under a "
                "spelling neither service lists is missing from this count."
            )
        listed = ", ".join(repr(one) for one in also)
        # The name asked for may itself be the former one, so it is bracketed too.
        spelt = (*_bracketed(name), *(s for one in also for s in _spellings(one)))
        return spelt, (
            outside + "It has been renamed, and BioStudies keeps the name each "
            f"study was submitted under, so the organism filter asked for {name!r} "
            f"and for {listed} as well, each also in the bracketed form NCBI writes "
            "for a moved genus. A study filed under a spelling neither service "
            "lists is still missing from this count."
        )

    @staticmethod
    def _search_query(args: Dict[str, Any], species_query) -> str:
        """Keywords, species and array platform, all of which must match."""
        parts = []
        if args.get("keywords"):
            parts.append(args["keywords"])
        if args.get("species"):
            parts.append(species_query(args["species"]))
        if args.get("array"):
            parts.append(_all_words(args["array"]))
        return parts[0] if len(parts) == 1 else " AND ".join(f"({p})" for p in parts)

    def _build_params(
        self, args: Dict[str, Any], also: Sequence[str] = ()
    ) -> Dict[str, Any]:
        """Build query parameters for BioStudies API"""
        params = {}
        tool_name = self.tool_config.get("name", "")

        if tool_name == "arrayexpress_search_experiments":
            query = self._search_query(
                args, lambda species: _filed_under(species, also)
            )
            if query:  # '*' finds nothing, no query finds everything
                params["query"] = query

            # CRITICAL: Always filter to ArrayExpress collection
            # This ensures we query the ORIGINAL ArrayExpress database only,
            # not the broader BioStudies repository
            params["collection"] = "arrayexpress"

            # Fetch a stable 100-row upstream window, then slice the exact
            # caller offset in run(). Mapping offset directly with
            # ``offset // limit`` silently rounded arbitrary offsets down
            # (offset=5, limit=10 returned offset=0 verbatim).
            params["pageSize"] = 100

            # BioStudies uses 1-based page numbers (page=0 is normalized to 1).
            offset = args.get("offset", 0)
            page_size = params["pageSize"]
            params["page"] = (offset // page_size) + 1

        return params

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the BioStudies API call for ArrayExpress data"""
        try:
            tool_name = self.tool_config.get("name", "")
            if tool_name == "arrayexpress_search_experiments":
                limit = arguments.get("limit", 10)
                offset = arguments.get("offset", 0)
                if (
                    isinstance(limit, bool)
                    or not isinstance(limit, int)
                    or not 1 <= limit <= 100
                ):
                    return {
                        "status": "error",
                        "error": "limit must be an integer between 1 and 100",
                    }
                if (
                    isinstance(offset, bool)
                    or not isinstance(offset, int)
                    or offset < 0
                ):
                    return {
                        "status": "error",
                        "error": "offset must be a non-negative integer",
                    }

            species = arguments.get("species")
            also, species_note = (), None
            if tool_name == "arrayexpress_search_experiments" and species:
                also, species_note = self._also_filed_as(species)

            url = self._build_url(arguments)
            params = self._build_params(arguments, also)

            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()

            # Check content type
            content_type = response.headers.get("content-type", "")
            if "json" not in content_type.lower():
                return {
                    "status": "error",
                    "error": f"API returned non-JSON content: {content_type}",
                    "url": response.url,
                }

            data = response.json()

            # A name such as 'axolotl' is no organism there, but may be a word.
            as_word = False
            if (
                tool_name == "arrayexpress_search_experiments"
                and species
                and not data.get("totalHits")
                and find_species(species) is None
            ):
                word_params = dict(
                    params, query=self._search_query(arguments, _all_words)
                )
                response = self.session.get(
                    url, params=word_params, timeout=self.timeout
                )
                response.raise_for_status()
                # The same check the first request makes: an outage page served
                # with HTTP 200 is not an answer about this species.
                content_type = response.headers.get("content-type", "")
                if "json" not in content_type.lower():
                    return {
                        "status": "error",
                        "error": f"API returned non-JSON content: {content_type}",
                        "url": response.url,
                    }
                data = response.json()
                if data.get("totalHits"):
                    params, as_word = word_params, True

            # Transform BioStudies response to match expected ArrayExpress format
            if tool_name == "arrayexpress_search_experiments":
                # BioStudies search response
                hits = data.get("hits", [])
                upstream_page_size = params["pageSize"]
                within_page = offset % upstream_page_size
                required = within_page + limit
                combined_hits = list(hits)
                total_hits = int(data.get("totalHits", len(combined_hits)))
                total_hits_exact = bool(data.get("isTotalHitsExact", False))
                last_page_hits = hits
                upstream_start = (params["page"] - 1) * upstream_page_size
                if (
                    required > len(combined_hits)
                    and upstream_start + len(combined_hits) < total_hits
                ):
                    next_params = dict(params, page=params["page"] + 1)
                    next_response = self.session.get(
                        url, params=next_params, timeout=self.timeout
                    )
                    next_response.raise_for_status()
                    next_content_type = next_response.headers.get("content-type", "")
                    if "json" not in next_content_type.lower():
                        return {
                            "status": "error",
                            "error": f"API returned non-JSON content: {next_content_type}",
                            "url": next_response.url,
                        }
                    next_data = next_response.json()
                    last_page_hits = next_data.get("hits", [])
                    combined_hits.extend(last_page_hits)
                    total_hits = max(
                        total_hits,
                        int(next_data.get("totalHits", total_hits)),
                    )
                    total_hits_exact = total_hits_exact or bool(
                        next_data.get("isTotalHitsExact", False)
                    )
                selected_hits = combined_hits[within_page : within_page + limit]
                covered_through = upstream_start + len(combined_hits)
                total_hits = max(total_hits, covered_through)
                buffered_more = within_page + len(selected_hits) < len(combined_hits)
                has_more = (
                    offset + len(selected_hits) < total_hits
                    if total_hits_exact
                    else (
                        buffered_more
                        or len(last_page_hits) == upstream_page_size
                        or offset + len(selected_hits) < total_hits
                    )
                )
                transformed_data = {
                    "experiments": selected_hits,
                    "totalHits": total_hits,
                    "totalHitsExact": total_hits_exact,
                    "totalHitsRelation": "exact" if total_hits_exact else "lower_bound",
                    "returned": len(selected_hits),
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + len(selected_hits) if has_more else None,
                    "result_set_complete": offset == 0 and not has_more,
                    "page": data.get("page", params["page"]),
                    "pageSize": limit,
                }
                if not total_hits_exact:
                    transformed_data["totalHitsWarning"] = (
                        "BioStudies reports isTotalHitsExact=false; totalHits is a "
                        "lower bound that can increase on later pages. Continue "
                        "with next_offset while has_more is true."
                    )
                found = {
                    "status": "success",
                    "data": transformed_data,
                    "count": len(selected_hits),
                    "url": response.url,
                }
                if as_word:
                    species_note = (
                        f"No experiment is filed under the organism {species!r}. "
                        "These only mention the word and may be of other species; "
                        "a scientific name ('Mus musculus') filters by organism. "
                        + (species_note or "")
                    ).strip()
                # An answer for a species outside the table says so even when it
                # holds studies: the organism filter may not have reached all.
                if species_note:
                    found["species_note"] = species_note
                return found

            elif tool_name == "arrayexpress_get_experiment":
                # BioStudies study response
                return {
                    "status": "success",
                    "data": data,
                    "url": response.url,
                }

            elif tool_name == "arrayexpress_get_experiment_files":
                # Extract files from BioStudies study
                files = []
                if "section" in data:
                    section = data.get("section", {})
                    files = self._extract_files_from_section(section)

                return {
                    "status": "success",
                    "data": files,
                    "count": len(files),
                    "url": response.url,
                }

            elif tool_name == "arrayexpress_get_experiment_samples":
                # Extract samples from BioStudies study
                section = data.get("section") or {}
                samples = self._extract_samples_from_section(section)
                factors = self._extract_rows_from_section(section, {"factors table"})
                declared = self._declared_sample_count(section)
                answer = {
                    "status": "success",
                    "data": samples,
                    "count": len(samples),
                    "url": response.url,
                }
                if declared is not None:
                    answer["declared_sample_count"] = declared
                # The experimental factor rows are a second table of the same
                # shape, under "Experimental Factors" rather than "Source
                # Characteristics". The extractor matched only the latter, so
                # the factors this tool's description promises were dropped
                # (10 of 20 arrayexpress accessions measured on 2026-12-29
                # carry them). They are a separate grouping of the same
                # samples, so they are a separate list and not mixed in.
                if factors:
                    answer["experimental_factor_groups"] = factors
                answer["note"] = self._sample_note(section, samples, factors, declared)
                if not samples and not factors:
                    answer["study_characteristics"] = self._study_level_attributes(
                        section
                    )
                return answer

            else:
                # Generic response
                return {
                    "status": "success",
                    "data": data,
                    "url": response.url,
                }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"BioStudies API error: {str(e)}",
                "url": url if "url" in locals() else None,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "url": url if "url" in locals() else None,
            }

    @classmethod
    def _iter_file_dicts(cls, entries):
        """Yield file dicts from a BioStudies "files" value of any nesting depth."""
        for entry in entries:
            if isinstance(entry, dict):
                yield entry
            elif isinstance(entry, list):
                yield from cls._iter_file_dicts(entry)

    def _extract_files_from_section(self, section: Dict[str, Any]) -> list:
        """Extract files from a BioStudies section"""
        files = []

        # Add files from current section. BioStudies nests the file entries one
        # level deeper as a list of lists ("files": [[{...}, {...}]]), so a plain
        # isinstance(entry, dict) check silently skipped every file and the tool
        # reported 0 files for experiments that have them.
        if "files" in section and isinstance(section["files"], list):
            for file_obj in self._iter_file_dicts(section["files"]):
                # BioStudies records each file's role (raw data, processed
                # data, IDF/SDRF MAGE-TAB annotation) only in its ``attributes``
                # list; the top-level ``type`` is the bare literal "file" for
                # every one of them. Dropping ``attributes`` left callers unable
                # to tell a processed-data matrix from a MAGE-TAB annotation
                # file -- a distinction this tool's description promises -- so
                # the name/value pairs are passed through.
                attributes = file_obj.get("attributes")
                files.append(
                    {
                        "name": file_obj.get("path", file_obj.get("name", "")),
                        "size": file_obj.get("size", 0),
                        "type": file_obj.get("type", ""),
                        "attributes": attributes
                        if isinstance(attributes, list)
                        else [],
                    }
                )

        # Recursively extract from subsections
        # Note: BioStudies subsections can be a list of lists
        if "subsections" in section and isinstance(section["subsections"], list):
            for subsection_group in section["subsections"]:
                # Handle both list of dicts and list of lists
                if isinstance(subsection_group, list):
                    for subsection in subsection_group:
                        if isinstance(subsection, dict):
                            files.extend(self._extract_files_from_section(subsection))
                elif isinstance(subsection_group, dict):
                    files.extend(self._extract_files_from_section(subsection_group))

        return files

    @classmethod
    def _iter_subsections(cls, section: Dict[str, Any]):
        """Every subsection of ``section``; BioStudies nests them as lists."""
        groups = section.get("subsections")
        if not isinstance(groups, list):
            return
        for group in groups:
            if isinstance(group, dict):
                yield group
            elif isinstance(group, list):
                for one in group:
                    if isinstance(one, dict):
                        yield one

    @classmethod
    def _iter_sections(cls, section: Dict[str, Any]):
        """``section`` and, depth first, every section under it."""
        if not isinstance(section, dict):
            return
        yield section
        for child in cls._iter_subsections(section):
            yield from cls._iter_sections(child)

    @staticmethod
    def _row(attributes: Any) -> Dict[str, Any]:
        """One table row as name -> value, keeping what BioStudies qualifies.

        Each attribute may carry ``valqual`` name/value pairs, and for a
        characteristics or factors row those are the only place the samples the
        row stands for are named: a ``search`` qualifier lists the row's raw
        data files, a ``url`` qualifier the ENA sample accessions. They were
        dropped, so a row reading "No. of Samples: 480" named none of its 480
        samples. A repeated attribute name used to overwrite the earlier value;
        the values are joined instead.
        """
        row: Dict[str, Any] = {}
        identifiers: list = []
        for attr in attributes if isinstance(attributes, list) else []:
            if not isinstance(attr, dict):
                continue
            name = attr.get("name", "")
            value = attr.get("value", "")
            if name in row and row[name] not in (None, ""):
                row[name] = f"{row[name]}; {value}"
            else:
                row[name] = value
            for qualifier in attr.get("valqual") or []:
                if not isinstance(qualifier, dict):
                    continue
                for one in _identifiers(qualifier):
                    if one not in identifiers:
                        identifiers.append(one)
        if row and identifiers:
            row["Sample Identifiers"] = identifiers
        return row

    @classmethod
    def _extract_rows_from_section(cls, section: Dict[str, Any], types: set) -> list:
        """Every row of the tables whose section type is in ``types``."""
        rows = []
        for one in cls._iter_sections(section):
            if (one.get("type") or "").lower() in types:
                row = cls._row(one.get("attributes"))
                if row:
                    rows.append(row)
        return rows

    def _extract_samples_from_section(self, section: Dict[str, Any]) -> list:
        """Extract sample information from a BioStudies section

        Fix-R14C-2: the literal "Samples" section is just a wrapper carrying
        aggregate summary attributes (e.g. "Sample count"), not per-sample
        data. Confirmed live via the raw BioStudies API (E-GEOD-33447) that
        the actual per-sample-group records live one level deeper, under a
        "Source Characteristics" subsection, as "Characteristics Table"
        entries (one per distinct combination of characteristics, e.g.
        age/tissue). Match those instead of the aggregate wrapper; "sample"
        (singular) is kept for any submission that uses that type directly on
        an individual record.
        """
        return self._extract_rows_from_section(
            section, {"sample", "characteristics table"}
        )

    @classmethod
    def _declared_sample_count(cls, section: Dict[str, Any]) -> Optional[int]:
        """The experiment's own "Sample count", from its "Samples" wrapper.

        A characteristics or factors row stands for a whole group of samples,
        so the number of rows is not the number of samples: E-MTAB-6819 has
        1344 samples in 4 characteristics rows, and E-GEOD-40576 194 in 4.
        Without this number an answer of 4 rows read as 4 samples.
        """
        for one in cls._iter_sections(section):
            if (one.get("type") or "").lower() != "samples":
                continue
            for attr in one.get("attributes") or []:
                if not isinstance(attr, dict):
                    continue
                if (attr.get("name") or "").lower() == "sample count":
                    try:
                        return int(str(attr.get("value")).strip())
                    except (TypeError, ValueError):
                        return None
        return None

    @classmethod
    def _sdrf_file(cls, section: Dict[str, Any]) -> Optional[str]:
        """The experiment's SDRF file name, the real per-sample table."""
        for one in cls._iter_sections(section):
            for file_obj in cls._iter_file_dicts(one.get("files") or []):
                path = str(file_obj.get("path") or file_obj.get("name") or "")
                if path.lower().endswith(".sdrf.txt"):
                    return path
        return None

    @classmethod
    def _study_level_attributes(cls, section: Dict[str, Any]) -> list:
        """The "Source Characteristics"/"Experimental Factors" own attributes.

        An experiment with no rows still describes its samples here, as one
        name/value pair per distinct value (Organism 'Homo sapiens', Organism
        part 'kidney tubule'). Answering with an empty list instead reported
        "no samples" for an experiment that declares 85 of them.
        """
        wanted = {"source characteristics", "experimental factors", "samples"}
        found = []
        for one in cls._iter_sections(section):
            if (one.get("type") or "").lower() not in wanted:
                continue
            for attr in one.get("attributes") or []:
                if not isinstance(attr, dict):
                    continue
                name, value = attr.get("name", ""), attr.get("value", "")
                if name and value and {"name": name, "value": value} not in found:
                    found.append({"name": name, "value": value})
        return found

    @classmethod
    def _sample_note(
        cls,
        section: Dict[str, Any],
        samples: list,
        factors: list,
        declared: Optional[int],
    ) -> str:
        """What the rows are, and where the per-sample table actually is."""
        sdrf = cls._sdrf_file(section)
        where = (
            f"the experiment's SDRF file {sdrf}"
            if sdrf
            else "the experiment's SDRF (sample and data relationship) file"
        )
        listed = (
            f"{declared} samples"
            if declared is not None
            else "the experiment's samples"
        )
        if not samples and not factors:
            return (
                "This experiment's BioStudies record carries no per-sample "
                "table: only the study-level values in study_characteristics. "
                f"The rows for {listed}, one per sample, are in {where}, which "
                "arrayexpress_get_experiment_files lists for download."
            )
        return (
            "Each row is a group, not a sample: BioStudies gives one row per "
            "distinct combination of values and says in 'No. of Samples' how "
            f"many samples it covers, so {len(samples)} characteristics rows "
            f"and {len(factors)} factor rows describe {listed}. The per-sample "
            f"rows, one per sample, are in {where}, which "
            "arrayexpress_get_experiment_files lists for download."
        )
