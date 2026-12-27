"""
MetaboAnalyst-style metabolomics analysis tool for ToolUniverse.

Provides metabolite name mapping, pathway enrichment analysis,
pathway library browsing, and metabolite set (biomarker) enrichment.

Uses the KEGG REST API (https://rest.kegg.jp/) for compound resolution
and pathway-metabolite mappings, and performs statistical enrichment
(hypergeometric / Fisher's exact test) locally.

No authentication required.
"""

import re
import requests
from math import comb, isfinite
from typing import Any, Dict, List, Optional, Tuple

from .base_tool import BaseTool
from .species_forms import KEGG, species_params
from .tool_registry import register_tool

KEGG_BASE = "https://rest.kegg.jp"

# ------------------------------------------------------------------
# Curated metabolite-set libraries for biomarker enrichment
# Each set: name -> list of common metabolite names
# Derived from SMPDB/HMDB pathway categories
# ------------------------------------------------------------------
BIOMARKER_SETS: Dict[str, List[str]] = {
    "Glycolysis and Gluconeogenesis": [
        "glucose",
        "pyruvate",
        "lactate",
        "fructose 1,6-bisphosphate",
        "glyceraldehyde 3-phosphate",
        "dihydroxyacetone phosphate",
        "phosphoenolpyruvate",
        "2-phosphoglycerate",
        "3-phosphoglycerate",
        "glucose 6-phosphate",
        "fructose 6-phosphate",
    ],
    "TCA Cycle": [
        "citrate",
        "isocitrate",
        "alpha-ketoglutarate",
        "succinate",
        "fumarate",
        "malate",
        "oxaloacetate",
        "pyruvate",
        "acetyl-CoA",
    ],
    "Urea Cycle": [
        "ornithine",
        "citrulline",
        "argininosuccinate",
        "arginine",
        "urea",
        "fumarate",
        "aspartate",
    ],
    "Amino Acid Metabolism": [
        "alanine",
        "glycine",
        "serine",
        "threonine",
        "valine",
        "leucine",
        "isoleucine",
        "proline",
        "phenylalanine",
        "tyrosine",
        "tryptophan",
        "aspartate",
        "glutamate",
        "lysine",
        "histidine",
        "methionine",
        "cysteine",
        "arginine",
        "asparagine",
        "glutamine",
    ],
    "Fatty Acid Biosynthesis": [
        "palmitic acid",
        "stearic acid",
        "oleic acid",
        "myristic acid",
        "lauric acid",
        "malonyl-CoA",
        "acetyl-CoA",
    ],
    "Fatty Acid Beta-Oxidation": [
        "palmitic acid",
        "palmitoylcarnitine",
        "acetyl-CoA",
        "octanoylcarnitine",
        "hexanoylcarnitine",
        "butyrylcarnitine",
        "acetylcarnitine",
        "carnitine",
    ],
    "Purine Metabolism": [
        "adenine",
        "guanine",
        "hypoxanthine",
        "xanthine",
        "uric acid",
        "inosine",
        "adenosine",
        "guanosine",
        "AMP",
        "GMP",
        "IMP",
    ],
    "Pyrimidine Metabolism": [
        "uracil",
        "thymine",
        "cytosine",
        "uridine",
        "thymidine",
        "cytidine",
        "UMP",
        "CMP",
        "orotate",
    ],
    "Glutathione Metabolism": [
        "glutathione",
        "glutamate",
        "cysteine",
        "glycine",
        "gamma-glutamylcysteine",
        "pyroglutamic acid",
        "5-oxoproline",
    ],
    "Tryptophan Metabolism": [
        "tryptophan",
        "kynurenine",
        "serotonin",
        "melatonin",
        "3-hydroxykynurenine",
        "quinolinic acid",
        "nicotinamide",
        "indole",
        "indole-3-acetic acid",
    ],
    "Bile Acid Biosynthesis": [
        "cholesterol",
        "cholic acid",
        "chenodeoxycholic acid",
        "deoxycholic acid",
        "lithocholic acid",
        "glycocholic acid",
        "taurocholic acid",
        "ursodeoxycholic acid",
    ],
    "Ketone Body Metabolism": [
        "acetoacetate",
        "3-hydroxybutyrate",
        "acetone",
        "acetyl-CoA",
    ],
    "Pentose Phosphate Pathway": [
        "glucose 6-phosphate",
        "6-phosphogluconate",
        "ribulose 5-phosphate",
        "ribose 5-phosphate",
        "xylulose 5-phosphate",
        "sedoheptulose 7-phosphate",
        "erythrose 4-phosphate",
        "fructose 6-phosphate",
        "glyceraldehyde 3-phosphate",
    ],
    "Sphingolipid Metabolism": [
        "sphingosine",
        "sphinganine",
        "ceramide",
        "sphingomyelin",
        "sphingosine 1-phosphate",
        "palmitoyl-CoA",
        "serine",
    ],
    "Arachidonic Acid Metabolism": [
        "arachidonic acid",
        "prostaglandin E2",
        "prostaglandin F2alpha",
        "thromboxane A2",
        "leukotriene B4",
        "leukotriene C4",
        "5-HETE",
        "12-HETE",
        "15-HETE",
    ],
    "Branched-Chain Amino Acid Degradation": [
        "valine",
        "leucine",
        "isoleucine",
        "alpha-ketoisovalerate",
        "alpha-ketoisocaproate",
        "alpha-keto-beta-methylvalerate",
        "isobutyryl-CoA",
        "isovaleryl-CoA",
        "methylbutyryl-CoA",
    ],
    "Histidine Metabolism": [
        "histidine",
        "histamine",
        "imidazole acetaldehyde",
        "urocanate",
        "glutamate",
        "methylhistidine",
    ],
    "Methionine and Cysteine Metabolism": [
        "methionine",
        "S-adenosylmethionine",
        "S-adenosylhomocysteine",
        "homocysteine",
        "cysteine",
        "cystathionine",
        "taurine",
    ],
    "Nicotinate and Nicotinamide Metabolism": [
        "nicotinamide",
        "nicotinate",
        "NAD+",
        "NADP+",
        "nicotinamide mononucleotide",
        "nicotinic acid mononucleotide",
        "quinolinic acid",
    ],
    "Pantothenate and CoA Biosynthesis": [
        "pantothenate",
        "pantetheine",
        "coenzyme A",
        "4-phosphopantothenate",
        "beta-alanine",
        "cysteine",
    ],
}


def _normalize(name: str) -> str:
    """Lowercase, strip whitespace, remove trailing acid/ate variants for matching."""
    return re.sub(r"\s+", " ", name.strip().lower())


def _sig(value: float, digits: int = 6) -> float:
    """Round a p-value/FDR to significant figures, not decimal places.

    round(p, 6) collapses every p-value below 5e-7 to 0.0, so the most
    significant pathways in an enrichment result were reported as p = 0.0 and
    FDR = 0.0 -- a value a hypergeometric test never produces. Keeping
    significant figures preserves 8.08e-12 while still shortening 0.0314159.
    """
    if not isinstance(value, (int, float)) or not isfinite(value) or value == 0:
        return value
    return float(f"{value:.{digits}g}")


def _enrichment_p(hits: int, background: int, set_size: int, query_size: int) -> float:
    """P(at least this many hits) under the hypergeometric distribution.

    Counted exactly with whole numbers, so it needs no scipy: importing
    scipy.stats took longer than the whole enrichment.
    """
    ways = sum(
        comb(set_size, i) * comb(background - set_size, query_size - i)
        for i in range(hits, min(set_size, query_size) + 1)
    )
    return ways / comb(background, query_size)


def _add_fdr(rows: List[Dict[str, Any]], tested: int) -> None:
    """Sort by p-value and add the Benjamini-Hochberg FDR, as R's p.adjust gives it.

    ``tested`` counts the sets without a hit too. They are left out of the rows
    (their p-value is 1), but they were tested, and correcting for the hit sets
    alone made every FDR too small.
    """
    rows.sort(key=lambda row: row["p_value"])
    fdr = 1.0
    for rank in range(len(rows), 0, -1):
        row = rows[rank - 1]
        fdr = min(fdr, row["p_value"] * tested / rank)
        row["fdr"] = _sig(fdr)
        row["p_value"] = _sig(row["p_value"])


def _is_metabolic(pathway_id: str) -> bool:
    """KEGG's metabolism maps; 015xx are drug resistance pathways."""
    number = re.sub(r"^[a-z]+", "", pathway_id)
    return number.isdigit() and int(number) < 2000 and not number.startswith("015")


def _is_global_map(pathway_id: str) -> bool:
    """01100, 01110 and 01120 draw all pathways of all organisms in one map."""
    return re.sub(r"^[a-z]+", "", pathway_id).startswith("011")


@register_tool("MetaboAnalystTool")
class MetaboAnalystTool(BaseTool):
    """
    Metabolomics analysis tool providing metabolite name mapping,
    pathway enrichment, pathway library listing, and biomarker
    set enrichment.  Uses KEGG REST API + local statistics.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "pathway_enrichment")

    # ----------------------------------------------------------
    # dispatch
    # ----------------------------------------------------------
    @species_params(organism=KEGG)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._dispatch(arguments)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "KEGG API timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Cannot connect to KEGG API"}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.endpoint == "pathway_enrichment":
            return self._pathway_enrichment(arguments)
        elif self.endpoint == "name_to_id":
            return self._name_to_id(arguments)
        elif self.endpoint == "get_pathway_library":
            return self._get_pathway_library(arguments)
        elif self.endpoint == "biomarker_enrichment":
            return self._biomarker_enrichment(arguments)
        return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    # ----------------------------------------------------------
    # helpers – KEGG API wrappers
    # ----------------------------------------------------------
    def _kegg_text(self, path: str, timeout: Optional[int] = None) -> str:
        """KEGG's answer, or "" when it does not know what was asked for.

        Any other refusal (403 when asked too often, 5xx) raises: it says nothing
        about the metabolite or organism and must not read as "not found".
        """
        resp = requests.get(f"{KEGG_BASE}/{path}", timeout=timeout or self.timeout)
        if resp.status_code in (400, 404):
            return ""
        if resp.status_code != 200:
            raise RuntimeError(
                f"KEGG refused a request (HTTP {resp.status_code}). "
                "Try again in a minute."
            )
        return resp.text

    def _kegg_find_forms(self, name: str) -> Dict[str, Tuple[str, str]]:
        """KEGG compounds called exactly this (""), and its L- and D-form.

        Each as (compound ID, name). KEGG keeps "Alanine" and "Lactate" as
        entries of their own, apart from the L-alanine and L-lactate its pathways
        use.
        """
        text = self._kegg_text(f"find/compound/{requests.utils.quote(name)}")
        names = {}
        for line in text.strip().split("\n"):
            cid, _, synonyms = line.partition("\t")
            for synonym in synonyms.split(";"):
                entry = (cid.replace("cpd:", ""), synonyms.split(";")[0].strip())
                names.setdefault(_normalize(synonym), entry)
        norm = _normalize(name)
        return {
            prefix: names[prefix + norm]
            for prefix in ("", "l-", "d-")
            if prefix + norm in names
        }

    def _kegg_find_compound(self, name: str) -> Optional[Tuple[str, str]]:
        """(KEGG compound ID, name) of the compound called exactly this, or None."""
        return self._kegg_find_forms(name).get("")

    def _kegg_get_compound_infos(self, compound_ids) -> Dict[str, Dict[str, Any]]:
        """Get compound details from KEGG, ten compounds (its maximum) a request."""
        ids = list(dict.fromkeys(compound_ids))
        infos: Dict[str, Dict[str, Any]] = {}
        for start in range(0, len(ids), 10):
            text = self._kegg_text(f"get/{'+'.join(ids[start : start + 10])}")
            for entry in text.split("\n///"):
                found = re.search(r"^ENTRY\s+(\S+)", entry, re.M)
                if found:
                    infos[found[1]] = self._parse_compound(found[1], entry)
        return infos

    def _parse_compound(self, compound_id: str, text: str) -> Dict[str, Any]:
        """Name, formula, masses and links to other databases of one entry."""
        info: Dict[str, Any] = {"kegg_id": compound_id}
        for line in text.split("\n"):
            if line.startswith("NAME"):
                names_part = line[12:].strip()
                info["name"] = names_part.rstrip(";").split(";")[0].strip()
            elif line.startswith("FORMULA"):
                info["formula"] = line[12:].strip()
            elif line.startswith("EXACT_MASS"):
                try:
                    info["exact_mass"] = float(line[12:].strip())
                except ValueError:
                    pass
            elif line.startswith("MOL_WEIGHT"):
                try:
                    info["mol_weight"] = float(line[12:].strip())
                except ValueError:
                    pass
            elif line.startswith("DBLINKS"):
                info["dblinks"] = self._parse_dblinks(line, text)
        return info

    @staticmethod
    def _parse_dblinks(first_line: str, full_text: str) -> Dict[str, str]:
        """Parse DBLINKS section from KEGG flat-file format."""
        links: Dict[str, str] = {}
        in_dblinks = False
        for line in full_text.split("\n"):
            if line.startswith("DBLINKS"):
                in_dblinks = True
                content = line[12:].strip()
            elif in_dblinks:
                if line.startswith(" ") or line.startswith("\t"):
                    content = line.strip()
                else:
                    break
            else:
                continue
            if in_dblinks and content:
                parts = content.split(":", 1)
                if len(parts) == 2:
                    db = parts[0].strip()
                    ids = parts[1].strip()
                    links[db] = ids
        return links

    def _kegg_list_pathways(self, organism: str) -> List[Dict[str, str]]:
        """List all KEGG pathways for an organism."""
        pathways = []
        for line in self._kegg_text(f"list/pathway/{organism}").strip().split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                pid = parts[0].strip()
                pname = parts[1].strip()
                # Remove organism suffix like " - Homo sapiens (human)"
                pname = re.sub(r"\s+-\s+[A-Z][a-z].*$", "", pname)
                pathways.append({"pathway_id": pid, "pathway_name": pname})
        return pathways

    def _kegg_pathway_compounds(self) -> Dict[str, List[str]]:
        """KEGG compound IDs of every reference pathway ("map00010": [...]).

        One request for all of them: asking pathway by pathway took about 100
        requests and two minutes.
        """
        text = self._kegg_text("link/compound/pathway", max(self.timeout, 60))
        compounds: Dict[str, List[str]] = {}
        for line in text.strip().split("\n"):
            pathway, _, compound = line.partition("\t")
            if compound:
                compounds.setdefault(pathway.replace("path:", ""), []).append(
                    compound.replace("cpd:", "")
                )
        if not compounds:
            raise RuntimeError(
                "KEGG did not return its pathway compounds. Try again in a minute."
            )
        return compounds

    # ----------------------------------------------------------
    # 1. Pathway Enrichment
    # ----------------------------------------------------------
    def _pathway_enrichment(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        metabolites = arguments.get("metabolites", [])
        if not metabolites or not isinstance(metabolites, list):
            return {
                "status": "error",
                "error": "metabolites must be a non-empty list of metabolite names",
            }
        organism = arguments.get("organism", "hsa")

        # Step 1: resolve metabolite names to KEGG compound IDs
        forms = {name: self._kegg_find_forms(name) for name in metabolites}
        unresolved = [name for name in metabolites if not forms[name]]

        if len(unresolved) == len(metabolites):
            return {
                "status": "error",
                "error": f"Could not resolve any metabolite names to KEGG IDs. Tried: {metabolites}",
            }

        # Step 2: get metabolic pathway list (filter to metabolic pathways)
        all_pathways = self._kegg_list_pathways(organism)
        # The global maps are left out: they hold thousands of compounds of all
        # organisms, which made the background larger and every p-value smaller.
        metabolic_pathways = [
            pw
            for pw in all_pathways
            if _is_metabolic(pw["pathway_id"]) and not _is_global_map(pw["pathway_id"])
        ]

        if not metabolic_pathways:
            return {
                "status": "error",
                "error": f"No metabolic pathways found for organism '{organism}'",
            }

        # Step 3: build pathway-compound map (use map prefix for compound links)
        compounds_of = self._kegg_pathway_compounds()
        pathway_compounds: Dict[str, List[str]] = {}
        for pw in metabolic_pathways:
            pid = pw["pathway_id"]
            map_id = "map" + re.sub(r"^[a-z]+", "", pid)
            compounds = compounds_of.get(map_id)
            if compounds:
                pathway_compounds[pid] = compounds

        # Step 4: collect background (all unique compounds across all pathways)
        all_compounds = set()
        for cids in pathway_compounds.values():
            all_compounds.update(cids)
        N = len(all_compounds)  # total background size

        if N == 0:
            return {
                "status": "error",
                "error": "No compound data found for pathways",
            }

        # The test models a draw from the background, so only the query compounds
        # that are in it count as drawn (KEGG lists many that are in no pathway).
        # Of a metabolite's forms, the one the pathways use: "alanine" is C01401,
        # which is in no pathway, and L-alanine (C00041) is in many.
        resolved = {}
        for name, found in forms.items():
            if found:
                candidates = list(found.values())
                used = [form for form in candidates if form[0] in all_compounds]
                resolved[name] = (used or candidates)[0]
        query_cids = {cid for cid, _ in resolved.values()}
        in_background = query_cids & all_compounds
        outside_background = sorted(query_cids - all_compounds)
        k = len(in_background)  # query size, as drawn from the background

        # Step 5: hypergeometric enrichment
        results = []
        for pw in metabolic_pathways:
            pid = pw["pathway_id"]
            if pid not in pathway_compounds:
                continue
            pw_cids = set(pathway_compounds[pid])
            m = len(pw_cids)  # pathway size
            overlap = query_cids & pw_cids
            x = len(overlap)  # overlap size
            if x == 0:
                continue
            # P(X >= x) using hypergeometric survival function
            p_value = _enrichment_p(x, N, m, k)
            fold_enrichment = (x / k) / (m / N) if m > 0 and k > 0 and N > 0 else 0

            results.append(
                {
                    "pathway_id": pid,
                    "pathway_name": pw["pathway_name"],
                    "p_value": p_value,
                    "fold_enrichment": round(fold_enrichment, 2),
                    "hit_count": x,
                    "pathway_size": m,
                    "hit_metabolites": sorted(overlap),
                }
            )

        _add_fdr(results, len(pathway_compounds))

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "organism": organism,
                "query_count": len(metabolites),
                "resolved_count": len(resolved),
                "resolved_as": {
                    n: f"{cid} {kegg}" for n, (cid, kegg) in resolved.items()
                },
                "unresolved": unresolved if unresolved else None,
                "background_size": N,
                "query_in_background": k,
                "query_outside_background": outside_background or None,
                "pathways_tested": len(pathway_compounds),
                "pathways_hit": len(results),
                "background": (
                    "all compounds of the organism's KEGG metabolic pathways, "
                    "without the global maps (011xx). KEGG gives the same "
                    "compounds for a pathway whatever the organism."
                ),
                "method": "hypergeometric (over-representation analysis)",
                "source": "KEGG",
            },
        }

    # ----------------------------------------------------------
    # 2. Name to ID mapping
    # ----------------------------------------------------------
    def _name_to_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        metabolites = arguments.get("metabolites", [])
        if not metabolites or not isinstance(metabolites, list):
            return {
                "status": "error",
                "error": "metabolites must be a non-empty list of metabolite names",
            }

        hits = [self._kegg_find_compound(name) for name in metabolites]
        infos = self._kegg_get_compound_infos(hit[0] for hit in hits if hit)

        results = []
        for name, hit in zip(metabolites, hits):
            entry: Dict[str, Any] = {"query": name, "match": None}
            if hit:
                cid, matched_name = hit
                entry["match"] = matched_name
                entry["kegg_id"] = cid
                # Get additional DB cross-references
                info = infos.get(cid, {})
                dblinks = info.get("dblinks", {})
                entry["hmdb_id"] = dblinks.get("HMDB", None)
                entry["pubchem_sid"] = dblinks.get("PubChem", None)
                entry["chebi_id"] = dblinks.get("ChEBI", None)
                entry["formula"] = info.get("formula", None)
                entry["exact_mass"] = info.get("exact_mass", None)
            else:
                entry["kegg_id"] = None
                entry["hmdb_id"] = None
                entry["pubchem_sid"] = None
                entry["chebi_id"] = None
                entry["formula"] = None
                entry["exact_mass"] = None
            results.append(entry)

        return {
            "status": "success",
            "data": results,
        }

    # ----------------------------------------------------------
    # 3. Pathway library listing
    # ----------------------------------------------------------
    def _get_pathway_library(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        organism = arguments.get("organism", "hsa")

        all_pathways = self._kegg_list_pathways(organism)
        if not all_pathways:
            return {
                "status": "error",
                "error": f"No pathways found for organism '{organism}'. Use KEGG organism code (hsa=human, mmu=mouse, rno=rat, dme=fly, sce=yeast).",
            }

        compounds_of = self._kegg_pathway_compounds()
        results = []
        for pw in all_pathways:
            pid = pw["pathway_id"]
            map_id = "map" + re.sub(r"^[a-z]+", "", pid)
            results.append(
                {
                    "pathway_id": pid,
                    "pathway_name": pw["pathway_name"],
                    "category": "metabolic" if _is_metabolic(pid) else "non-metabolic",
                    "compound_count": len(compounds_of.get(map_id, [])),
                }
            )

        # Sort: metabolic first, then by compound count
        results.sort(
            key=lambda r: (
                -1 if r["category"] == "metabolic" else 0,
                -r["compound_count"],
            )
        )

        metabolic_count = sum(1 for r in results if r["category"] == "metabolic")
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "organism": organism,
                "total_pathways": len(results),
                "metabolic_pathways": metabolic_count,
                "source": "KEGG",
            },
        }

    # ----------------------------------------------------------
    # 4. Biomarker / metabolite-set enrichment
    # ----------------------------------------------------------
    def _biomarker_enrichment(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        metabolites = arguments.get("metabolites", [])
        if not metabolites or not isinstance(metabolites, list):
            return {
                "status": "error",
                "error": "metabolites must be a non-empty list of metabolite names",
            }

        query_set = {_normalize(m) for m in metabolites}

        # Build background: union of all metabolites across all sets
        all_metabolites_set = set()
        for mset in BIOMARKER_SETS.values():
            for m in mset:
                all_metabolites_set.add(_normalize(m))
        not_in_library = sorted(query_set - all_metabolites_set)

        N = len(all_metabolites_set)  # background size
        k = len(query_set & all_metabolites_set)  # query size, as drawn from it

        results = []
        for set_name, set_members in BIOMARKER_SETS.items():
            normalized_members = {_normalize(m) for m in set_members}
            m = len(normalized_members)  # set size
            overlap = query_set & normalized_members
            x = len(overlap)

            if x == 0:
                continue

            p_value = _enrichment_p(x, N, m, k)
            fold_enrichment = (x / k) / (m / N) if m > 0 and k > 0 and N > 0 else 0

            results.append(
                {
                    "metabolite_set": set_name,
                    "p_value": p_value,
                    "fold_enrichment": round(fold_enrichment, 2),
                    "hit_count": x,
                    "set_size": m,
                    "hit_metabolites": sorted(overlap),
                }
            )

        _add_fdr(results, len(BIOMARKER_SETS))

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "query_count": len(metabolites),
                "query_in_background": k,
                "query_not_in_library": not_in_library or None,
                "background_size": N,
                "sets_tested": len(BIOMARKER_SETS),
                "sets_hit": len(results),
                "library": "MetaboAnalyst-style SMPDB/HMDB metabolite sets",
                "method": "hypergeometric (over-representation analysis)",
            },
        }
