"""Coding variant fraction tool.

The implementation is inlined below rather than loaded from
``skills/tooluniverse-variant-analysis/scripts/variant_fraction.py`` at
runtime: that path is resolved relative to the repository root, so it does not
exist under site-packages and the tool failed for every install from PyPI.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict

import pandas as pd

from .base_tool import BaseTool
from .tool_registry import register_tool

# This ran as a standalone script before it was inlined here, and kept its
# progress `print()` calls: a tool writing to stdout corrupts any caller that
# parses stdout (the CLI and the MCP server both do), and the same facts are
# already in the returned payload. Log them instead.
logger = logging.getLogger(__name__)


CODING_SO_TERMS = {
    "synonymous_variant",
    "missense_variant",
    "splice_region_variant",
    "stop_gained",
    "stop_lost",
    "start_lost",
    "frameshift_variant",
    "inframe_insertion",
    "inframe_deletion",
}


NON_CODING_SO_TERMS = {
    "intron_variant",
    "3_prime_UTR_variant",
    "5_prime_UTR_variant",
    "upstream_gene_variant",
    "downstream_gene_variant",
    "intergenic_variant",
}


def compute_variant_fraction(
    file_path: str,
    vaf_threshold: float = 0.3,
    annotation: str = "synonymous_variant",
    header_rows: int = 1,
    vaf_col: str = "",
    so_col: str = "",
) -> dict:
    """Compute fraction of variants with a specific annotation.

    Uses CODING variants as denominator (synonymous, missense, splice_region,
    stop_gained/lost, start_lost, frameshift, inframe indels).

    Returns dict with: total_variants, vaf_filtered, coding_variants_below_vaf,
    matching_annotation, fraction, naive_fraction, vaf_column, so_column.
    """
    # Load file
    if file_path.endswith(".xlsx"):
        if header_rows == 2:
            df = pd.read_excel(file_path, header=[0, 1])
        else:
            df = pd.read_excel(file_path)
    else:
        with open(file_path, encoding="utf-8", errors="replace") as handle:
            header = handle.readline()
        df = pd.read_csv(file_path, sep="\t" if "\t" in header else ",")

    total = len(df)
    logger.debug("Loaded: %s; columns: %s", df.shape, list(df.columns)[:10])

    # Auto-detect VAF and SO columns if not provided
    if not vaf_col:
        for col in df.columns:
            col_str = str(col).lower()
            if "variant allele freq" in col_str or "vaf" in col_str:
                vaf_col = col
                break

    if not so_col:
        for col in df.columns:
            col_str = str(col).lower()
            if "sequence ontology" in col_str:
                so_col = col
                break

    if not vaf_col or not so_col:
        raise ValueError(
            f"Could not find VAF column ({vaf_col}) or SO column ({so_col}). "
            f"Available columns: {list(df.columns)}"
        )

    logger.debug("VAF column: %s; SO column: %s", vaf_col, so_col)

    # Filter by VAF threshold
    vaf_text = df[vaf_col].astype("string").str.strip()
    is_percent = vaf_text.str.endswith("%").fillna(False).astype(bool)
    vaf = pd.to_numeric(vaf_text.str.rstrip("%"), errors="coerce").astype("float64")
    vaf = vaf.where(~is_percent, vaf / 100.0)
    notes = []
    n_unreadable = int(vaf.isna().sum())
    if n_unreadable:
        notes.append(
            f"{n_unreadable} variant(s) have no readable VAF and were left out."
        )
    if vaf_threshold <= 1 and vaf.max() > 1.5:
        notes.append(
            f"The VAF column goes up to {vaf.max():g}, so it looks like percent, but "
            f"the threshold is {vaf_threshold:g}. Give vaf_threshold in the same unit."
        )
    df_filtered = df[vaf < vaf_threshold]
    logger.debug("Variants with VAF < %s: %d", vaf_threshold, len(df_filtered))

    # Filter to coding variants only
    coding_mask = pd.Series(
        [any(t in str(x) for t in CODING_SO_TERMS) for x in df_filtered[so_col]],
        index=df_filtered.index,
        dtype=bool,
    )
    df_coding = df_filtered[coding_mask]
    logger.debug("Coding variants: %d", len(df_coding))

    # Count target annotation
    target_mask = (
        df_coding[so_col].astype(str).str.contains(annotation, na=False, regex=False)
    )
    n_target = int(target_mask.sum())
    fraction = n_target / len(df_coding) if len(df_coding) > 0 else None
    # The naive fraction is documented as the fraction "over all VAF-filtered
    # records", but its numerator used to be `n_target`, counted over the CODING
    # subset only -- a coding-restricted numerator over an unrestricted
    # denominator, which is the fraction of nothing. Count the annotation over
    # the same VAF-filtered frame the denominator comes from. Confirmed on a
    # 6-row table (3 intron_variant, 1 synonymous, 1 missense, 1 3'UTR, all VAF
    # below threshold): annotation=intron_variant reported naive_fraction 0.0
    # where 3 of the 6 VAF-filtered records are intron_variant, i.e. 0.5.
    naive_mask = (
        df_filtered[so_col].astype(str).str.contains(annotation, na=False, regex=False)
    )
    n_target_all = int(naive_mask.sum())
    naive = n_target_all / len(df_filtered) if len(df_filtered) > 0 else None
    if fraction is None:
        notes.append(
            f"No coding variant has a VAF below {vaf_threshold:g}, so there is no fraction."
        )
    # A requested annotation outside the CODING allowlist cannot be found by a
    # search of the coding subset, so `fraction` is 0.0 by construction rather
    # than by observation. Reported bare it reads as "this annotation does not
    # occur in the data": for annotation=intron_variant above, matching_annotation
    # 0 and fraction 0.0 came back a plain success for a table that is half
    # intron_variant.
    if annotation not in CODING_SO_TERMS:
        where = (
            "a NON-coding term"
            if annotation in NON_CODING_SO_TERMS
            else "not one of the coding terms"
        )
        notes.append(
            f"'{annotation}' is {where}, so it is excluded from the coding "
            f"denominator this tool counts over: matching_annotation and "
            f"fraction are 0 by construction, not because the annotation is "
            f"absent from the data. {n_target_all} of the {len(df_filtered)} "
            f"VAF-filtered record(s) carry it -- see naive_fraction, which "
            f"counts over all VAF-filtered records. The coding allowlist is: "
            + ", ".join(sorted(CODING_SO_TERMS))
            + "."
        )

    logger.debug(
        "%s: %d (coding fraction %s, naive fraction %s)",
        annotation,
        n_target,
        fraction,
        naive,
    )
    for note in notes:
        logger.debug("Note: %s", note)

    return {
        "total_variants": int(total),
        "vaf_filtered": int(len(df_filtered)),
        "coding_variants_below_vaf": int(len(df_coding)),
        "matching_annotation": n_target,
        # The same annotation counted over every VAF-filtered record, which is
        # the numerator of naive_fraction. Published beside it so the two
        # fractions' numerators are both visible rather than one being implied.
        "matching_annotation_all_records": n_target_all,
        "annotation_is_coding": annotation in CODING_SO_TERMS,
        "fraction": fraction,
        "naive_fraction": naive,
        "vaf_column": str(vaf_col),
        "so_column": str(so_col),
        "vaf_threshold": float(vaf_threshold),
        "annotation": str(annotation),
        "notes": notes,
    }


@register_tool("CodingVariantFractionTool")
class CodingVariantFractionTool(BaseTool):
    """Compute fraction of coding variants matching a given SO annotation below a VAF threshold.

    CODING allowlist (denominator): synonymous_variant, missense_variant,
    splice_region_variant, stop_gained, stop_lost, start_lost,
    frameshift_variant, inframe_insertion, inframe_deletion. Intronic,
    UTR, intergenic, and up/downstream records are excluded.
    """

    def __init__(self, tool_config: Dict[str, Any], **kwargs):
        super().__init__(tool_config)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        file_path = arguments.get("file", "")
        vaf_threshold = float(arguments.get("vaf_threshold", 0.3))
        annotation = arguments.get("annotation", "synonymous_variant")
        header_rows = int(arguments.get("header_rows", 1))
        vaf_col = arguments.get("vaf_col", "") or ""
        so_col = arguments.get("so_col", "") or ""

        if not file_path or not os.path.exists(file_path):
            return {"status": "error", "error": f"File not found: {file_path}"}
        if header_rows not in (1, 2):
            return {
                "status": "error",
                "error": f"header_rows must be 1 or 2, got {header_rows}",
            }

        try:
            result = compute_variant_fraction(
                file_path=file_path,
                vaf_threshold=vaf_threshold,
                annotation=annotation,
                header_rows=header_rows,
                vaf_col=vaf_col,
                so_col=so_col,
            )
        except ValueError as exc:
            return {"status": "error", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": f"Variant fraction failed: {exc}"}

        return {"status": "success", "data": result}
