"""Guide to Pharmacology (GtoPdb) tools, answered from PubChem's copy.

Since December 2026 GtoPdb itself answers registered users only: every
/services path returns 401 and every /DATA download redirects to a login page.
GtoPdb deposits its data in PubChem, which serves it openly (ODbL / CC BY-SA
4.0) under GtoPdb's own target and ligand IDs. Measured 2026-12-25:

    interactions   PubChem table "consolidatedcompoundtarget"   24,621 rows
    ligands        Entrez pcsubstance, by source name           14,091 records
    structures     PUG REST compound properties, by CID

PubChem does not carry GtoPdb's target classification, selectivity, primary
target flag or labelled flag. Those fields are null, and filters on them are
refused: null is not "no".
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .provider_rate_limit import enforce_provider_rate_limit
from .tool_registry import register_tool

SDQ_URL = "https://pubchem.ncbi.nlm.nih.gov/sdq/sphinxql.cgi"
PUG_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
SOURCE_NAME = "IUPHAR/BPS Guide to PHARMACOLOGY"
SOURCE = "Guide to PHARMACOLOGY (GtoPdb), as deposited in PubChem"
LICENSE = "GtoPdb: ODbL, contents CC BY-SA 4.0"

DEFAULT_LIMIT = 25
MAX_LIMIT = 200
MAX_ROWS = 10000  # PubChem's own limit for one table query
MAX_RANKED = 300  # ligand records read at once to put exact names first

_SPECIES = {
    "human": "homo sapiens",
    "mouse": "mus musculus",
    "rat": "rattus norvegicus",
}
# UniProt and GtoPdb both name these targets by the chemical name.
_TARGET_WORDS = {"serotonin": "5-hydroxytryptamine", "adrenoceptor": "adrenergic"}
# GtoPdb writes the subtype as one word with a Greek letter: "beta-adrenoceptor"
# matches nothing, "β2-adrenoceptor" is a whole word in PubChem's index.
_GREEK = re.compile(r"^(alpha|beta|gamma|delta|epsilon|kappa|mu|sigma)\d*$")

# The tags GtoPdb puts on its ligand records in PubChem.
_LIGAND_TYPES = {
    "synthetic organic": ("gtopdb_synthetic_organic", "Synthetic organic"),
    "peptide": ("gtopdb_peptide", "Peptide"),
    "natural product": ("gtopdb_natural_product", "Natural product"),
    "metabolite": ("gtopdb_metabolite", "Metabolite"),
    "antibody": ("gtopdb_antibody", "Antibody"),
    "nucleic acid": ("gtopdb_nucleic_acid", "Nucleic acid"),
}
_APPROVED_TAG = "gtopdb_approved"

# Ligand fields GtoPdb fills on its own site and PubChem's copy does not carry.
# Reported as null with nothing beside them, they read as facts about the
# ligand: `chemblId: null` for aspirin says GtoPdb has no ChEMBL id for it,
# when GtoPdb's own record is CHEMBL25. Measured 2026-12-28: null in 25 of 25
# ligands returned for aspirin, morphine, insulin, dopamine and imatinib.
_LIGAND_NULL_NOTE = (
    "labelled, species, chemblId, uniprotId and inn are not in this copy and "
    "are null for every ligand -- null here is not 'none': use UniChem or "
    "ChEMBL_search_molecules for the ChEMBL id. withdrawn is true only where "
    "PubChem carries GtoPdb's withdrawn tag, so null means 'not tagged', not "
    "'not withdrawn'. smiles, inchi, inchiKey and iupacName come from PubChem "
    "and are null for a ligand with no PubChem compound record, which is most "
    "peptides and antibodies."
)


class _Unanswered(RuntimeError):
    """A question that could not be answered, with the reason for the caller."""


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _as_number(value: Any) -> Any:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _norm(value: Any) -> str:
    return re.sub(r"[\s_\-]+", " ", str(value or "")).strip().lower()


def _paging(arguments: Dict[str, Any]) -> tuple:
    limit = _as_int(arguments.get("limit") or arguments.get("max_results"))
    limit = min(limit, MAX_LIMIT) if limit and limit > 0 else DEFAULT_LIMIT
    return limit, max(_as_int(arguments.get("offset")) or 0, 0)


def _page(key: str, page: List[Any], total: int, limit: int, offset: int) -> Dict:
    next_offset = offset + len(page)
    has_more = bool(page) and next_offset < total
    return {
        "source": SOURCE,
        "license": LICENSE,
        "total_matches": total,
        "returned": len(page),
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
        "result_set_complete": offset == 0 and not has_more,
        key: page,
    }


def _rank(needle: str, *names: Any) -> tuple:
    """An exact name before one that starts with it, before the rest."""
    best = (3, 0)
    for name in filter(None, map(_norm, names)):
        if name == needle:
            return (0, 0)
        if name.startswith(needle):
            best = min(best, (1, len(name)))
        elif needle in name:
            best = min(best, (2, len(name)))
    return best


def _species_name(taxname: Any) -> Optional[str]:
    """GtoPdb's word for the three usual species, PubChem's name for others."""
    for word, latin in _SPECIES.items():
        if str(taxname or "").lower().startswith(latin):
            return word.capitalize()
    return taxname or None


def _is_species(taxname: Any, wanted: str) -> bool:
    wanted, name = wanted.strip().lower(), str(taxname or "").lower()
    if wanted in _SPECIES:
        return name.startswith(_SPECIES[wanted])
    return bool(name) and wanted in name


def _affinity(value: Any) -> Dict[str, Optional[str]]:
    """'7.9' is one value; '8.4 - 9.4' is the lowest and highest reported."""
    text = str(value or "").strip()
    low, dash, high = (part.strip() for part in text.partition(" - "))
    return {
        "affinity": text or None,
        "affinityHigh": high if dash else None,
        "affinityMedian": None if dash else (text or None),
        "affinityLow": low if dash else None,
    }


def _interaction(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "targetId": _as_int(row.get("srctarget")),
        "targetName": str(row.get("srctargetname") or "").strip(),
        "targetGeneSymbol": row.get("genename"),
        "targetUniprotId": row.get("protacxn"),
        "targetSpecies": _species_name(row.get("taxname")),
        "ligandId": _as_int(row.get("srccmpd")),
        "ligandName": row.get("synonym") or row.get("cmpdname"),
        "ligandPubchemCid": row.get("cid"),
        "action": row.get("action"),
        "affinityUnits": row.get("actname"),
        **_affinity(row.get("actvalue")),
        "pubmedIds": [p for p in str(row.get("pmids") or "").split("|") if p],
        # Filled from the ligand records by _add_ligand_status.
        "ligandType": None,
        "approvedLigand": None,
        # Not in PubChem's copy.
        "type": None,
        "selectivity": None,
        "primaryTarget": None,
    }


# What makes two rows one interaction.
_SAME = ("srccmpd", "srctarget", "taxname", "action", "actname", "actvalue", "pmids")


def _join_halves(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per interaction.

    For many rat and mouse targets PubChem lists an interaction twice, once with
    the gene and no protein, once with the protein and no gene. The subunits of a
    complex are also rows without a gene; they stay apart.
    """
    halves: Dict[tuple, tuple] = {}
    for row in rows:
        if bool(row.get("genename")) != bool(row.get("protacxn")):
            same = tuple(row.get(column) for column in _SAME)
            genes, proteins = halves.setdefault(same, ([], []))
            (genes if row.get("genename") else proteins).append(row)
    dropped = set()
    for genes, proteins in halves.values():
        if (
            len({row["genename"] for row in genes}) == 1
            and len({row["protacxn"] for row in proteins}) == 1
        ):
            for gene, protein in zip(genes, proteins):
                gene.update({k: v for k, v in protein.items() if v and not gene.get(k)})
                dropped.add(id(protein))
    return [row for row in rows if id(row) not in dropped]


def _ligand(record: Dict[str, Any]) -> Dict[str, Any]:
    comments = record.get("commentlist") or []
    tags = {c.split(" ")[0].rstrip(":") for c in comments if c.startswith("gtopdb_")}
    names = [
        s
        for s in record.get("synonymlist") or []
        if not re.fullmatch(r"GTPL\d+", str(s))
    ]
    about = "IUPHAR/BPS Guide to Pharmacology (GtoPdb) Comment:"
    cids = record.get("compoundidlist") or []
    return {
        "ligandId": _as_int(record.get("sourceid")),
        "name": names[0] if names else None,
        "rawName": names[0] if names else None,
        "synonyms": "|".join(names[1:]),
        "type": next((n for t, n in _LIGAND_TYPES.values() if t in tags), None),
        "approved": _APPROVED_TAG in tags,
        "whoEssential": "gtopdb_who" in tags,
        "comment": next(
            (c[len(about) :].strip() for c in comments if c.startswith(about)), None
        ),
        "clinicalUse": next(
            (
                c.partition(":")[2].strip()
                for c in comments
                if c.startswith("gtopdb_clinical_use:")
            ),
            None,
        ),
        "pubchemCid": str(cids[0]) if cids else None,
        "pubchemSid": str(record.get("sid") or "") or None,
        "smiles": None,
        "inchi": None,
        "inchiKey": None,
        "iupacName": None,
        # Not in PubChem's copy, or for a few ligands only.
        "withdrawn": True if "gtopdb_withdrawn" in tags else None,
        "labelled": None,
        "species": None,
        "chemblId": None,
        "uniprotId": None,
        "inn": None,
    }


@register_tool("GtoPdbRESTTool")
class GtoPdbRESTTool(BaseTool):
    """One GtoPdb lookup, answered from PubChem's copy of GtoPdb.

    The class name is older than the transport; configs and the registry use it.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = (tool_config.get("fields") or {}).get(
            "operation", "search_targets"
        )

    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Never raises; returns {status, data} or {status, error}."""
        arguments = dict(arguments or {})
        try:
            handler = {
                "search_targets": self._search_targets,
                "search_ligands": self._search_ligands,
                "interactions": self._interactions,
                "ligand_properties": self._ligand_properties,
            }[self.operation]
            return {"status": "success", "data": handler(arguments)}
        except _Unanswered as error:
            return {"status": "error", "error": str(error)}
        except requests.exceptions.RequestException as error:
            return {
                "status": "error",
                "error": f"Failed to reach PubChem's copy of GtoPdb: {error}",
            }
        except Exception as error:  # noqa: BLE001 - run() must never raise
            return {"status": "error", "error": f"Unexpected GtoPdb error: {error}"}

    # Requests ---------------------------------------------------------- #
    def _json(self, method: str, url: str, what: str, **kwargs) -> Dict[str, Any]:
        response = request_with_retry(
            requests, method, url, timeout=self.timeout, max_attempts=3, **kwargs
        )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code != 200 or not isinstance(payload, dict):
            raise _Unanswered(
                f"PubChem's {what} answered HTTP {response.status_code} without "
                "usable data, so nothing was looked up. This says nothing about "
                "what GtoPdb holds; try again later."
            )
        return payload

    def _rows(self, columns: str, *filters: Dict[str, str], any_of=()) -> List[Dict]:
        """All GtoPdb rows of PubChem's compound-target table that match."""
        where: Dict[str, Any] = {"ands": [{"dsn": "IUPHAR"}, *filters]}
        if any_of:
            where["ors"] = list(any_of)
        query = {
            "select": ",".join(dict.fromkeys(["dsn", *columns.split(","), *_SAME])),
            "collection": "consolidatedcompoundtarget",
            "where": where,
            "start": 1,
            "limit": MAX_ROWS,
        }
        payload = self._json(
            "GET",
            SDQ_URL,
            "compound-target table",
            params={"infmt": "json", "outfmt": "json", "query": json.dumps(query)},
        )
        answer = (payload.get("SDQOutputSet") or [{}])[0]
        status = answer.get("status") or {}
        if status.get("code") != 0:
            raise _Unanswered(
                "PubChem's compound-target table refused the query, so nothing was "
                f"looked up: {status.get('error') or 'no reason given'}"
            )
        if answer.get("totalCount", 0) > MAX_ROWS:
            raise _Unanswered(
                f"{answer['totalCount']} rows match, more than PubChem returns at "
                "once. Ask for something narrower."
            )
        # PubChem matches words, so check the source as well.
        return _join_halves(
            [r for r in answer.get("rows") or [] if r.get("dsn") == SOURCE_NAME]
        )

    def _entrez(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        key = self.credential("NCBI_API_KEY") or ""
        enforce_provider_rate_limit("ncbi", key, 10.0 if key else 3.0)
        data = {"db": "pcsubstance", "retmode": "json", **params}
        if key:
            data["api_key"] = key
        payload = self._json(
            "POST", f"{EUTILS_URL}/{endpoint}.fcgi", "substance search", data=data
        )
        if payload.get("error"):
            raise _Unanswered(f"NCBI could not answer: {payload['error']}")
        return payload

    def _ligand_ids(self, term: str, start: int, count: int) -> tuple:
        """(total, PubChem substance IDs) of the GtoPdb ligands matching a term."""
        result = self._entrez(
            "esearch",
            {
                "term": f'"{SOURCE_NAME}"[SourceName] AND {term}',
                "retstart": start,
                "retmax": count,
                "sort": "relevance",
            },
        ).get("esearchresult")
        if not isinstance(result, dict) or "count" not in result:
            raise _Unanswered("NCBI's substance search gave no usable answer.")
        return int(result["count"]), result.get("idlist") or []

    def _ligand_records(self, ids: List[str]) -> List[Dict[str, Any]]:
        if not ids:
            return []
        result = self._entrez("esummary", {"id": ",".join(ids)}).get("result") or {}
        records = [_ligand(result[i]) for i in ids if i in result]
        if len(records) != len(ids):
            raise _Unanswered("NCBI left out some of the ligand records asked for.")
        return records

    def _add_structures(self, ligands: List[Dict[str, Any]]) -> Dict[str, Dict]:
        """Fill in the structures; returns PubChem's properties by CID."""
        cids = sorted({x["pubchemCid"] for x in ligands if x["pubchemCid"]})
        if not cids:
            return {}
        payload = self._json(
            "POST",
            f"{PUG_URL}/compound/cid/property/SMILES,InChI,InChIKey,IUPACName,"
            "MolecularWeight,XLogP,TPSA,HBondDonorCount,HBondAcceptorCount,"
            "RotatableBondCount/JSON",
            "compound properties",
            data={"cid": ",".join(cids)},
        )
        if not isinstance(payload.get("PropertyTable"), dict):
            raise _Unanswered(
                "PubChem's compound properties gave no usable answer. This does not "
                "mean that the ligand has no structure; try again later."
            )
        rows = payload["PropertyTable"].get("Properties") or []
        found = {str(row.get("CID")): row for row in rows}
        for ligand in ligands:
            row = found.get(ligand["pubchemCid"] or "", {})
            ligand["smiles"] = row.get("SMILES")
            ligand["inchi"] = row.get("InChI")
            ligand["inchiKey"] = row.get("InChIKey")
            ligand["iupacName"] = row.get("IUPACName")
        return found

    def _add_ligand_status(self, interactions: List[Dict[str, Any]]) -> bool:
        """Fill in ligandType and approvedLigand; False when that failed."""
        ids = sorted({x["ligandId"] for x in interactions if x["ligandId"]})
        if not ids:
            return True
        term = " OR ".join(f"{i}[SourceID]" for i in ids)
        try:
            _, found = self._ligand_ids(f"({term})", 0, len(ids) * 2)
            records = {x["ligandId"]: x for x in self._ligand_records(found)}
        except (_Unanswered, requests.exceptions.RequestException):
            return False
        for item in interactions:
            record = records.get(item["ligandId"])
            if record:
                item["ligandType"] = record["type"]
                item["approvedLigand"] = record["approved"]
        return True

    # Targets ------------------------------------------------------------ #
    def _search_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("name") or arguments.get("query") or "").strip()
        gene = str(arguments.get("gene_symbol") or "").strip()
        notes: list = []
        if arguments.get("type"):
            raise _Unanswered(
                "Filtering by target type is not possible: GtoPdb's target "
                "classification is behind its login and is not in the copy these "
                "tools read. Search by name or gene_symbol without type."
            )
        if not query and not gene:
            raise _Unanswered("Give a target name or a gene_symbol.")

        filters, any_of = [], []
        if gene:
            filters.append({"genename": gene})
        words = [_TARGET_WORDS.get(w, w) for w in query.lower().split()]
        if words:
            text = " ".join(words)
            any_of = [
                {column: value}
                for column in ("srctargetname", "protname", "genename")
                for value in dict.fromkeys((query, text))
            ]
        columns = "srctarget,srctargetname,protname,protacxn,genename,taxname"
        rows = self._rows(columns, *filters, any_of=any_of)
        # "beta-adrenoceptor" is one word; its parts are searched separately.
        parts = [part for word in words for part in word.split("-") if part]
        dropped = [part for part in parts if _GREEK.match(part)]
        if not rows and dropped and len(dropped) < len(parts):
            kept = [part for part in parts if part not in dropped]
            rows = self._rows(
                columns,
                *filters,
                any_of=[
                    {column: value}
                    for column in ("srctargetname", "protname", "genename")
                    for value in (" ".join(kept),)
                ],
            )
            if rows:
                notes.append(
                    f"Nothing matches '{query}'. GtoPdb writes the subtype with a "
                    f"Greek letter, so {', '.join(dropped)} was dropped and these "
                    f"match '{' '.join(kept)}'."
                )
        targets: Dict[Any, Dict[str, Any]] = {}
        for row in rows:
            if gene and _norm(row.get("genename")) != _norm(gene):
                continue
            target_id = _as_int(row.get("srctarget"))
            target = targets.setdefault(
                target_id,
                {
                    "targetId": target_id,
                    "name": str(row.get("srctargetname") or "").strip(),
                    "rawName": str(row.get("srctargetname") or "").strip(),
                    "proteinName": row.get("protname"),
                    "geneSymbol": row.get("genename"),
                    "uniprotId": row.get("protacxn"),
                    "species": [],
                    "interactionCount": 0,
                    # Not in PubChem's copy.
                    "type": None,
                    "familyId": None,
                    "familyName": None,
                    "abbreviation": None,
                    "systematicName": None,
                    "hgncId": None,
                    "synonyms": None,
                },
            )
            target["interactionCount"] += 1
            species = _species_name(row.get("taxname"))
            if species and species not in target["species"]:
                target["species"].append(species)
                if species == "Human":  # symbols differ in case between species
                    for field, column in (
                        ("proteinName", "protname"),
                        ("geneSymbol", "genename"),
                        ("uniprotId", "protacxn"),
                    ):
                        if row.get(column):
                            target[field] = row[column]
        notes.append(
            "Only targets with at least one ligand interaction are in this copy "
            "(2,083 of GtoPdb's about 3,400), found by GtoPdb name, UniProt protein "
            "name or gene symbol; GtoPdb's own synonyms, types and families are not."
        )
        needle = _norm(query or gene)
        found = sorted(
            targets.values(),
            key=lambda t: (
                _rank(needle, t["geneSymbol"], t["name"], t["proteinName"]),
                -t["interactionCount"],
                t["targetId"] or 0,
            ),
        )
        limit, offset = _paging(arguments)
        data = _page(
            "targets", found[offset : offset + limit], len(found), limit, offset
        )
        data["note"] = " ".join(notes)
        return data

    # Ligands ------------------------------------------------------------ #
    def _search_ligands(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("name") or arguments.get("query") or "").strip()
        wanted = _norm(arguments.get("type"))
        approved = arguments.get("approved") or arguments.get("approved_only")
        if wanted == "approved":
            wanted, approved = "", True
        if wanted and wanted not in _LIGAND_TYPES:
            valid = [name for _, name in _LIGAND_TYPES.values()] + ["Approved"]
            raise _Unanswered(
                f"Cannot filter ligands by type={arguments['type']!r}. "
                f"Valid values: {', '.join(valid)}. GtoPdb's labelled and inorganic "
                "flags are not in the copy these tools read, and its withdrawn flag is "
                "there for 4 drugs only."
            )
        words = re.findall(r"[^\W_][\w.\-']*", query)
        if query and not words:
            raise _Unanswered(f"'{query}' holds no letters or digits to search for.")
        if not words and not wanted and not approved:
            raise _Unanswered("Give at least one of name, type or approved.")

        tags = [f"{_LIGAND_TYPES[wanted][0]}[Comment]"] if wanted else []
        if approved:
            tags.append(f"{_APPROVED_TAG}[Comment]")
        term = " AND ".join([f'"{word}"[Synonym]' for word in words] + tags)

        limit, offset = _paging(arguments)
        notes = []
        total, ids = self._ligand_ids(term, 0, MAX_RANKED)
        if not total and words and all(len(word) > 2 for word in words):
            term = " AND ".join([f"{word}*[Synonym]" for word in words] + tags)
            total, ids = self._ligand_ids(term, 0, MAX_RANKED)
            if total:
                notes.append("No ligand has that whole word; these begin with it.")
        if words and total <= MAX_RANKED:
            needle = _norm(query)
            ligands = self._ligand_records(ids)
            ligands.sort(
                key=lambda x: (
                    _rank(needle, x["name"]),
                    _rank(needle, *x["synonyms"].split("|")),
                    x["ligandId"] or 0,
                )
            )
            page = ligands[offset : offset + limit]
        else:
            if offset + limit > len(ids):
                total, ids = self._ligand_ids(term, offset, limit)
            else:
                ids = ids[offset : offset + limit]
            page = self._ligand_records(ids)
            if words:
                notes.append(
                    f"{total} ligands match, too many to put exact names first; they "
                    "are in NCBI's order. Give a fuller name."
                )
        self._add_structures(page)
        data = _page("ligands", page, total, limit, offset)
        if wanted:
            notes.append(
                "About a quarter of the ligands carry no type in this copy, so a "
                "type filter misses them."
            )
        notes.append(_LIGAND_NULL_NOTE)
        data["note"] = " ".join(notes)
        return data

    # Interactions ------------------------------------------------------- #
    def _interactions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = str(arguments.get("gene_symbol") or "").strip()
        species = str(arguments.get("species") or "").strip()
        filters, checks = [], []
        for column, keys in (
            ("srctarget", ("targetId", "target_id")),
            ("srccmpd", ("ligandId", "ligand_id")),
        ):
            value = next((arguments[k] for k in keys if arguments.get(k)), None)
            if value is None:
                continue
            number = _as_int(value)
            if number is None:
                raise _Unanswered(f"{keys[0]} must be a number, not {value!r}.")
            filters.append({column: str(number)})
            checks.append((column, str(number)))
        if gene:
            filters.append({"genename": gene})
        if not filters:
            raise _Unanswered("Give one of targetId, ligandId or gene_symbol.")

        rows = [
            row
            for row in self._rows(
                "cid,cmpdname,srccmpd,synonym,srctarget,srctargetname,protacxn,"
                "genename,taxname,action,actname,actvalue,pmids",
                *filters,
            )
            if all(str(row.get(column)) == value for column, value in checks)
            and (not gene or _norm(row.get("genename")) == _norm(gene))
        ]
        kept = [
            r for r in rows if not species or _is_species(r.get("taxname"), species)
        ]
        kept.sort(
            key=lambda r: (
                _as_int(r.get("srctarget")) or 0,
                _as_int(r.get("srccmpd")) or 0,
                str(r.get("taxname")),
                str(r.get("actname")),
                str(r.get("actvalue")),
            )
        )
        limit, offset = _paging(arguments)
        page = [_interaction(row) for row in kept[offset : offset + limit]]
        data = _page("interactions", page, len(kept), limit, offset)
        if rows and not kept:
            names = sorted({str(_species_name(r.get("taxname"))) for r in rows})
            data["note"] = (
                f"No interaction for species '{species}'. The {len(rows)} there are "
                f"for: {', '.join(names)}."
            )
        elif not rows:
            data["note"] = (
                "GtoPdb lists no interaction here. It curates selected targets and "
                "ligands, so this is not evidence that there is none: approved drugs "
                "can be absent too. For more, run "
                "ChEMBL_search_targets(pref_name__contains=...) to get a "
                "target_chembl_id, then "
                "ChEMBL_search_activities(target_chembl_id=...)."
            )
        else:
            data["note"] = (
                "selectivity, primaryTarget and type are not in this copy and are null."
            )
            if not self._add_ligand_status(page):
                data["note"] += (
                    " ligandType and approvedLigand are null because looking them up "
                    "failed; that does not mean 'not approved'."
                )
        return data

    # Ligand properties --------------------------------------------------- #
    def _ligand_properties(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ligand_id = _as_int(arguments.get("ligand_id") or arguments.get("ligandId"))
        if ligand_id is None:
            raise _Unanswered("ligand_id is required (GtoPdb ligand ID, e.g. 4139).")
        _, ids = self._ligand_ids(f"{ligand_id}[SourceID]", 0, 5)
        ligand = next(
            (x for x in self._ligand_records(ids) if x["ligandId"] == ligand_id), None
        )
        if ligand is None:
            raise _Unanswered(
                f"GtoPdb has no ligand {ligand_id} among those it deposited in "
                "PubChem. GtoPdb_search_ligands finds IDs by name."
            )
        row = self._add_structures([ligand]).get(ligand["pubchemCid"] or "")
        data = {
            "source": SOURCE,
            "license": LICENSE,
            "ligandId": ligand_id,
            "ligand": ligand,
            "properties": None,
        }
        if not row:
            data["note"] = (
                "PubChem has no compound structure for this ligand, so there are no "
                "properties. Peptides and antibodies mostly have none. "
                + _LIGAND_NULL_NOTE
            )
            return data
        weight, logp = _as_number(row.get("MolecularWeight")), row.get("XLogP")
        donors, acceptors = row.get("HBondDonorCount"), row.get("HBondAcceptorCount")
        rules = [(weight, 500), (logp, 5), (donors, 5), (acceptors, 10)]
        data["properties"] = {
            "hydrogenBondAcceptors": acceptors,
            "hydrogenBondDonors": donors,
            "rotatableBonds": row.get("RotatableBondCount"),
            "topologicalPolarSurfaceArea": row.get("TPSA"),
            "molecularWeight": weight,
            "logP": logp,
            "lipinskisRuleOfFive": None
            if any(value is None for value, _ in rules)
            else sum(value > most for value, most in rules),
        }
        data["note"] = (
            "Computed by PubChem, whose methods differ from GtoPdb's: aspirin has 4 "
            "hydrogen bond acceptors here and 3 in GtoPdb. molecularWeight is the "
            "average weight; lipinskisRuleOfFive counts violations. "
            + _LIGAND_NULL_NOTE
        )
        return data
