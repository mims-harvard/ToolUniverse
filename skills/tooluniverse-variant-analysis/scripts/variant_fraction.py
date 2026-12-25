#!/usr/bin/env python3
"""Calculate fraction of variants with a specific annotation.

Uses the correct convention: denominator is CODING variants only
(synonymous, missense, stop_gained, frameshift, etc.), excluding
intronic/UTR/intergenic records.

Usage:
    python variant_fraction.py --file variants.xlsx --vaf-threshold 0.3 \
        --annotation synonymous_variant --header-rows 2
"""

import argparse
import sys

import pandas as pd


CODING_SO_TERMS = {
    "synonymous_variant", "missense_variant", "splice_region_variant",
    "stop_gained", "stop_lost", "start_lost", "frameshift_variant",
    "inframe_insertion", "inframe_deletion",
}

NON_CODING_SO_TERMS = {
    "intron_variant", "3_prime_UTR_variant", "5_prime_UTR_variant",
    "upstream_gene_variant", "downstream_gene_variant",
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
    print(f"Loaded: {df.shape}")
    print(f"Columns: {list(df.columns)[:10]}")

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

    print(f"VAF column: {vaf_col}")
    print(f"SO column: {so_col}")

    # Filter by VAF threshold
    vaf_text = df[vaf_col].astype("string").str.strip()
    is_percent = vaf_text.str.endswith("%").fillna(False).astype(bool)
    vaf = pd.to_numeric(vaf_text.str.rstrip("%"), errors="coerce").astype("float64")
    vaf = vaf.where(~is_percent, vaf / 100.0)
    notes = []
    n_unreadable = int(vaf.isna().sum())
    if n_unreadable:
        notes.append(f"{n_unreadable} variant(s) have no readable VAF and were left out.")
    if vaf_threshold <= 1 and vaf.max() > 1.5:
        notes.append(
            f"The VAF column goes up to {vaf.max():g}, so it looks like percent, but "
            f"the threshold is {vaf_threshold:g}. Give vaf_threshold in the same unit."
        )
    df_filtered = df[vaf < vaf_threshold]
    print(f"Variants with VAF < {vaf_threshold}: {len(df_filtered)}")

    # Filter to coding variants only
    coding_mask = pd.Series(
        [any(t in str(x) for t in CODING_SO_TERMS) for x in df_filtered[so_col]],
        index=df_filtered.index,
        dtype=bool,
    )
    df_coding = df_filtered[coding_mask]
    print(f"Coding variants: {len(df_coding)}")

    # Count target annotation
    target_mask = (
        df_coding[so_col].astype(str).str.contains(annotation, na=False, regex=False)
    )
    n_target = int(target_mask.sum())
    fraction = n_target / len(df_coding) if len(df_coding) > 0 else None
    naive = n_target / len(df_filtered) if len(df_filtered) > 0 else None
    if fraction is None:
        notes.append(
            f"No coding variant has a VAF below {vaf_threshold:g}, so there is no fraction."
        )

    print(f"{annotation}: {n_target}")
    if fraction is not None:
        print(f"Fraction (coding denominator): {fraction:.4f}")
        print(f"For comparison, naive fraction (all variants): {naive:.4f}")
    for note in notes:
        print(f"Note: {note}")

    return {
        "total_variants": int(total),
        "vaf_filtered": int(len(df_filtered)),
        "coding_variants_below_vaf": int(len(df_coding)),
        "matching_annotation": n_target,
        "fraction": fraction,
        "naive_fraction": naive,
        "vaf_column": str(vaf_col),
        "so_column": str(so_col),
        "vaf_threshold": float(vaf_threshold),
        "annotation": str(annotation),
        "notes": notes,
    }


def main():
    parser = argparse.ArgumentParser(description="Variant fraction calculator")
    parser.add_argument("--file", required=True, help="Variant Excel or CSV file")
    parser.add_argument("--vaf-threshold", type=float, default=0.3,
                       help="VAF threshold (variants below this)")
    parser.add_argument("--annotation", default="synonymous_variant",
                       help="SO annotation to count")
    parser.add_argument("--header-rows", type=int, default=1,
                       help="Number of header rows (1 or 2)")
    parser.add_argument("--vaf-col", default="", help="VAF column name")
    parser.add_argument("--so-col", default="", help="Sequence Ontology column name")
    args = parser.parse_args()

    try:
        compute_variant_fraction(
            file_path=args.file,
            vaf_threshold=args.vaf_threshold,
            annotation=args.annotation,
            header_rows=args.header_rows,
            vaf_col=args.vaf_col,
            so_col=args.so_col,
        )
    except ValueError as exc:
        print(str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
