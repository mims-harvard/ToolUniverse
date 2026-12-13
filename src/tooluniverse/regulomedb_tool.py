import requests
from typing import Any, Dict
from .base_tool import BaseTool
from .tool_registry import register_tool


@register_tool("RegulomeDBRESTTool")
class RegulomeDBRESTTool(BaseTool):
    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        # The search API moved to its own subdomain: regulomedb.org/regulome-search/
        # now 404s for every variant, and api.regulomedb.org/search answers with
        # the same response shape. The endpoint itself is in the tool config.
        self.base_url = "https://api.regulomedb.org"
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.timeout = 30

    def _build_url(self, args: Dict[str, Any]) -> str:
        url = self.tool_config["fields"]["endpoint"]
        for k, v in args.items():
            url = url.replace(f"{{{k}}}", str(v))
        return url

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        # Accept 'variant' as alias for 'rsid' (used by RegulomeDB_get_score)
        if "rsid" not in arguments and arguments.get("variant"):
            arguments = dict(arguments, rsid=arguments["variant"])
        try:
            url = self._build_url(arguments)
            response = self.session.get(url, timeout=self.timeout)
            response.raise_for_status()
            raw = response.json()
        except Exception as e:
            return {"status": "error", "error": f"RegulomeDB API error: {str(e)}"}

        # Extract the key RegulomeDB fields; @graph contains raw ENCODE datasets
        # (hundreds of entries) and is not useful for most callers.
        variants = raw.get("variants", [])
        if not variants:
            return {
                "status": "error",
                "error": f"No RegulomeDB results for rsID '{arguments.get('rsid', '')}'",
            }

        nearby_snps = raw.get("nearby_snps", []) or []
        nearby_snp_offset = max(int(arguments.get("nearby_snp_offset") or 0), 0)
        nearby_snp_limit = max(
            1, min(int(arguments.get("nearby_snp_limit") or 10), 500)
        )
        nearby_snp_page = nearby_snps[
            nearby_snp_offset : nearby_snp_offset + nearby_snp_limit
        ]
        next_nearby_snp_offset = nearby_snp_offset + len(nearby_snp_page)
        if next_nearby_snp_offset >= len(nearby_snps):
            next_nearby_snp_offset = None

        result = {
            "rsid": arguments.get("rsid", ""),
            "assembly": raw.get("assembly"),
            "query_coordinates": raw.get("query_coordinates"),
            "regulome_score": raw.get("regulome_score"),
            "variants": variants,
            "features": raw.get("features"),
            "nearby_snps": nearby_snp_page,
            "nearby_snps_total": len(nearby_snps),
            "nearby_snps_returned": len(nearby_snp_page),
            "nearby_snps_truncated": next_nearby_snp_offset is not None,
            "next_nearby_snp_offset": next_nearby_snp_offset,
            "notifications": raw.get("notifications"),
            "total_supporting_datasets": len(raw.get("@graph", [])),
        }
        result.update(self._summarize_motifs(raw.get("@graph", [])))
        result.update(self._summarize_evidence(raw.get("@graph", [])))
        return {"status": "success", "data": result, "url": url}

    # RegulomeDB records a motif hit under two methods: "PWMs" (the position
    # weight matrix matched here) and "footprints" (a DNase footprint was called
    # for that factor here). The site's Motifs tab lists the union of the two,
    # one row per target label -- so PWM rows alone undercount it. `features`
    # only carries booleans (`PWM: true`), which cannot answer "how many motifs
    # are annotated here" at all.
    MOTIF_METHODS = ("PWMs", "footprints")

    @staticmethod
    def _summarize_motifs(graph):
        """Motif annotations from the evidence graph, matching the Motifs tab.

        Target labels are kept verbatim: RegulomeDB emits a combined label such
        as "STAT5A, STAT5B" for a matrix shared by two factors, and the site
        shows it as a single motif row. Splitting it would undercount.
        """
        rows = []
        for entry in graph or []:
            method = entry.get("method")
            if method not in RegulomeDBRESTTool.MOTIF_METHODS:
                continue
            rows.append(
                {
                    "target_label": entry.get("target_label"),
                    "method": method,
                    "chrom": entry.get("chrom"),
                    "start": entry.get("start"),
                    "end": entry.get("end"),
                    "strand": entry.get("strand"),
                }
            )

        by_target = {}
        for row in rows:
            target = row["target_label"]
            slot = by_target.setdefault(
                target, {"target_label": target, "methods": set(), "n_records": 0}
            )
            slot["methods"].add(row["method"])
            slot["n_records"] += 1

        motifs = [
            {
                "target_label": v["target_label"],
                "methods": sorted(v["methods"]),
                "n_records": v["n_records"],
            }
            for v in by_target.values()
        ]
        motifs.sort(key=lambda m: str(m["target_label"] or ""))

        return {
            "motifs": motifs,
            "motif_count": len(motifs),
            "motif_records": len(rows),
            "motif_note": (
                "motif_count is the number of distinct motif target labels across "
                "PWM and footprint evidence, matching the RegulomeDB Motifs tab. "
                "A combined label such as 'STAT5A, STAT5B' counts as one motif."
            ),
        }

    # The evidence graph (`@graph`) is where RegulomeDB keeps the regulatory
    # annotations the score is built from: eQTLs name the GENE whose expression
    # the variant affects (carried in `value`), ChIP-seq names the TF bound here
    # (`target_label`), Histone ChIP-seq the histone mark, chromatin-state the
    # state label, DNase/ATAC the open-chromatin biosamples. Returning only
    # `total_supporting_datasets` (a bare count of these rows) and the boolean
    # `features` flags left every one of those facts unreachable: a caller was
    # told `QTL: true` but never which gene, `ChIP: true` but never which factor.
    # One label-carrying evidence category is capped to keep the response small.
    EVIDENCE_LABEL_CAP = 200

    @staticmethod
    def _evidence_label_field(method):
        """Return (source_key, label_type) for a RegulomeDB evidence method.

        The biologically meaningful label lives under a different key per
        method: the bound factor / histone mark in ``target_label`` for ChIP
        evidence, and the regulated feature (the eQTL's gene, the chromatin
        state) in ``value`` for QTL and state evidence.
        """
        method = method or ""
        label_fields = {
            "ChIP-seq": ("target_label", "bound_factor"),
            "Histone ChIP-seq": ("target_label", "histone_mark"),
            "chromatin state": ("value", "chromatin_state"),
            "DNase-seq": (None, "chromatin_accessibility"),
            "ATAC-seq": (None, "chromatin_accessibility"),
            "PWMs": ("target_label", "motif"),
            "footprints": ("target_label", "motif"),
        }
        if method in label_fields:
            return label_fields[method]
        if "QTL" in method:
            # eQTLs/caQTLs/dsQTLs name the regulated gene/feature in `value`.
            return ("value", "regulated_gene" if method == "eQTLs" else "regulated_feature")
        return ("target_label", None)

    @staticmethod
    def _summarize_evidence(graph):
        """Per-method breakdown of the RegulomeDB evidence graph.

        Groups the raw ``@graph`` rows by ``method`` and, for each, surfaces the
        distinct biosamples and the distinct labels that carry the biology
        (TFs, histone marks, eQTL genes, chromatin states), matching the
        categories the RegulomeDB site shows. The raw rows themselves are not
        returned -- there can be thousands -- but every category and its labels
        are now reachable instead of collapsed into one count.
        """
        cap = RegulomeDBRESTTool.EVIDENCE_LABEL_CAP
        groups = {}
        for entry in graph or []:
            method = entry.get("method")
            if not method:
                continue
            slot = groups.setdefault(
                method, {"n_records": 0, "labels": set(), "biosamples": set()}
            )
            slot["n_records"] += 1
            field, _ = RegulomeDBRESTTool._evidence_label_field(method)
            if field:
                value = entry.get(field)
                if value:
                    slot["labels"].add(value)
            bio = entry.get("biosample_ontology")
            if isinstance(bio, dict) and bio.get("term_name"):
                slot["biosamples"].add(bio["term_name"])

        summary = []
        for method, slot in groups.items():
            _, label_type = RegulomeDBRESTTool._evidence_label_field(method)
            labels = sorted(slot["labels"])
            biosamples = sorted(slot["biosamples"])
            summary.append(
                {
                    "method": method,
                    "label_type": label_type,
                    "n_records": slot["n_records"],
                    "n_labels": len(labels),
                    "labels": labels[:cap],
                    "labels_truncated": len(labels) > cap,
                    "n_biosamples": len(biosamples),
                    "biosamples": biosamples[:cap],
                    "biosamples_truncated": len(biosamples) > cap,
                }
            )
        summary.sort(key=lambda s: (-s["n_records"], str(s["method"])))

        eqtl_target_genes = sorted(
            {
                entry.get("value")
                for entry in graph or []
                if entry.get("method") == "eQTLs" and entry.get("value")
            }
        )

        return {
            "evidence_summary": summary,
            "eqtl_target_genes": eqtl_target_genes,
            "evidence_note": (
                "evidence_summary breaks the supporting datasets down by method "
                "(ChIP-seq bound factors, Histone ChIP-seq marks, eQTL regulated "
                "genes, chromatin states, DNase/ATAC accessibility). labels carry "
                "the biology for each method and are capped at "
                f"{cap} distinct values (labels_truncated flags the cap); the raw "
                "per-dataset rows (total_supporting_datasets) are not returned. "
                "eqtl_target_genes lists the genes this variant is an eQTL for."
            ),
        }
