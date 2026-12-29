"""
GWAS Study Deep Dive & Meta-Analysis

A comprehensive skill for comparing GWAS studies, performing meta-analyses, and
assessing study quality and replication across different cohorts.

Author: ToolUniverse
Date: 2026-02-13
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
import math
import re
from collections import Counter, defaultdict


# A 95% CI as the GWAS Catalog prints it: "[1.05-1.12]", "[1.17 - 1.21]",
# "[1.28, 2.02]", "[-0.07--0.03]".
_NUMBER = r"-?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?"
_RANGE_RE = re.compile(rf"({_NUMBER})\s*[-,\u2013]\s*({_NUMBER})")

# A beta as the Catalog prints it: magnitude, unit, direction. The unit is the
# literal word "unit" when the paper named none -- "0.28 unit decrease".
_BETA_RE = re.compile(
    rf"^\s*({_NUMBER})\s*(.*?)\s*(increase|decrease)\s*$", re.IGNORECASE
)

# What _effect_size calls an odds-ratio effect. Any other scale is the unit of a
# continuous trait, as the Catalog spells it.
ODDS_RATIO = "odds ratio"

# Units that name no scale. The Catalog writes "unit" itself when the paper gave
# none, so two studies both saying "unit" are not thereby on one scale.
_UNNAMED_UNITS = {"", "unit", "units", "nr", "n/a", "-"}

_COMPLEMENT = {"A": "T", "T": "A", "C": "G", "G": "C"}

# "C/T (forward) G/A (reverse)", "C/G/T (forward)" -- the alleles of the variant
# itself, as gwas_get_snp_by_id gives them.
_ALLELES_RE = re.compile(r"([ACGT](?:/[ACGT])*)\s*\((forward|reverse)\)", re.IGNORECASE)


def _p_text(p: float) -> str:
    """The Catalog has p-values below 1e-308, which a float turns into 0."""
    return f"p={p:.2e}" if p > 0 else "p<1e-300"


def _number(value) -> Optional[float]:
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _one_variant(assoc: Dict) -> bool:
    """False for a haplotype or an interaction.

    The Catalog marks these; the effect then belongs to several variants
    together, so it is not an effect of the variant being looked up and cannot
    be pooled with one.
    """
    return not assoc.get("multi_snp_haplotype") and not assoc.get("snp_interaction")


def _effect_allele(assoc: Dict, rs_id: Optional[str] = None) -> Optional[str]:
    """The allele the effect is given for; None when the study did not say.

    ``snp_effect_allele`` names one allele per variant of the association, as
    "rs401681-C", and an interaction row names two. Without ``rs_id`` the first
    readable allele is taken, whichever variant it belongs to; pass ``rs_id`` to
    take only the allele of that variant.
    """
    for text in assoc.get("snp_effect_allele") or []:
        variant, _, allele = str(text).rpartition("-")
        if rs_id and variant.strip().lower() != rs_id.strip().lower():
            continue
        allele = allele.strip().upper()
        if re.fullmatch(r"[ACGT]+", allele):
            return allele
    return None


def _odds_ratio(assoc: Dict) -> Optional[float]:
    value = _number(assoc.get("or_value") or assoc.get("or_per_copy_num"))
    return value if value and value > 0 else None


def _beta(assoc: Dict):
    """The Catalog's beta, split into magnitude, unit and direction."""
    return _BETA_RE.match(str(assoc.get("beta") or ""))


def _unit(text: str) -> Optional[str]:
    """The unit a beta is given in, or None when the Catalog named none.

    Spelling is folded to lower case so that one study's "umol/L" and another's
    "umol/l" are read as the one scale they are.
    """
    unit = " ".join(str(text).split()).lower()
    return None if unit in _UNNAMED_UNITS else unit


def _direction(assoc: Dict) -> Optional[int]:
    """+1 if the effect allele raises the trait or risk, -1 if it lowers it."""
    odds_ratio = _odds_ratio(assoc)
    if odds_ratio is not None and odds_ratio != 1:
        return 1 if odds_ratio > 1 else -1
    match = _beta(assoc)
    return {"increase": 1, "decrease": -1}[match.group(3).lower()] if match else None


def _effect_size(
    assoc: Dict,
) -> Tuple[Optional[float], Optional[float], Optional[str], str]:
    """(effect, SE, scale, "") of an association, or (None, None, None, why not).

    Two scales are read, and the caller never mixes them:

    * ``ODDS_RATIO``, where the effect is a log odds ratio.
    * the unit of a continuous trait, where the effect is the change in that
      unit per copy of the effect allele.

    The Catalog writes a beta as magnitude, unit and direction -- "0.28 mmol/L
    decrease" -- so two studies that name the same unit are on one scale and
    their effects can be pooled on it. Where the paper named no unit the Catalog
    writes the word "unit" itself, which says nothing: log odds, a standard
    deviation and mg/dl all come back as "0.28 unit decrease". Those stay out of
    every pool; their own numbers are still reported per study.

    The direction word carries the sign. The CI is printed either as the
    magnitude ("0.28 unit decrease", "[0.27-0.29]") or signed ("1.34 unit
    decrease", "[-1.3--1.38]"), so the sign is taken from the word and the width
    from the two bounds.
    """
    odds_ratio = _odds_ratio(assoc)
    beta = _beta(assoc)
    if odds_ratio is None and beta is None:
        return None, None, None, "no effect size"
    match = _RANGE_RE.search(str(assoc.get("range") or ""))
    if not match:
        return None, None, None, "no confidence interval"
    low, high = sorted((float(match.group(1)), float(match.group(2))))
    if odds_ratio is not None:
        if not 0 < low < high or not low <= odds_ratio <= high:
            return None, None, None, "confidence interval does not fit the odds ratio"
        se = (math.log(high) - math.log(low)) / (2 * 1.96)
        return math.log(odds_ratio), se, ODDS_RATIO, ""
    unit = _unit(beta.group(2))
    if unit is None:
        return (
            None,
            None,
            None,
            "effect given as a change in units the Catalog does not name",
        )
    size = float(beta.group(1))
    sign = -1 if beta.group(3).lower() == "decrease" else 1
    if low < 0 < high:
        fits = low <= sign * size <= high  # a CI across zero carries its own sign
    else:
        low, high = sorted((abs(low), abs(high)))
        fits = low <= abs(size) <= high
    if not fits:
        return None, None, None, "confidence interval does not fit the effect size"
    se = (high - low) / (2 * 1.96)
    if se <= 0:
        return None, None, None, "confidence interval has no width"
    return sign * abs(size), se, unit, ""


def _forward_alleles(tu, rs_id: str) -> Optional[set]:
    """The variant's own alleles on the forward strand, or None if not known.

    The Catalog gives them as "C/T (forward) G/A (reverse)"; the reverse group is
    the same two alleles named from the other strand, so only the forward names
    are kept.
    """
    answer = tu.run({"name": "gwas_get_snp_by_id", "arguments": {"rs_id": rs_id}})
    if not isinstance(answer, dict):
        return None
    record = answer.get("data") if isinstance(answer.get("data"), dict) else answer
    alleles = set()
    for group, strand in _ALLELES_RE.findall(str(record.get("alleles") or "")):
        letters = {letter.upper() for letter in group.split("/")}
        alleles |= (
            letters
            if strand.lower() == "forward"
            else {_COMPLEMENT[letter] for letter in letters}
        )
    return alleles or None


def _strand_ambiguous(alleles: set) -> bool:
    """True when both strands name the same alleles.

    A C/G or an A/T variant reads the same from either strand, so a study that
    reported the other strand's allele cannot be told apart from one that
    reported the other allele. Nothing in the record resolves it.
    """
    return alleles == {_COMPLEMENT[letter] for letter in alleles}


def _on_forward(allele: str, alleles: Optional[set]) -> Tuple[Optional[str], str]:
    """(the allele named on the forward strand, a note), or (None, why not)."""
    if alleles is None or allele in alleles:
        return allele, ""
    flipped = "".join(_COMPLEMENT[letter] for letter in reversed(allele))
    if flipped in alleles:
        return flipped, f"reported as {allele} on the reverse strand"
    return None, (
        f"effect given for {allele}, which is not an allele of this variant "
        f"({'/'.join(sorted(alleles))}) on either strand"
    )


@dataclass
class StudyMetadata:
    """Metadata for a GWAS study."""
    accession_id: str
    trait: str
    sample_size: int
    ancestry: List[str]
    platform: Optional[str] = None
    snp_count: Optional[int] = None
    publication_year: Optional[int] = None
    first_author: Optional[str] = None
    has_summary_stats: bool = False

    @classmethod
    def from_gwas_catalog(cls, study_data: dict) -> "StudyMetadata":
        """Create StudyMetadata from GWAS Catalog study data."""
        # Parse sample size from text
        sample_size_text = study_data.get('initial_sample_size', '0')
        sample_size = cls._parse_sample_size(sample_size_text)

        return cls(
            accession_id=study_data['accession_id'],
            trait=study_data['disease_trait'],
            sample_size=sample_size,
            ancestry=study_data.get('discovery_ancestry', []),
            platform=study_data.get('platforms'),
            snp_count=study_data.get('snp_count'),
            has_summary_stats=study_data.get('full_summary_stats_available', False)
        )

    @classmethod
    def from_opentargets(cls, study_data: dict) -> "StudyMetadata":
        """Create StudyMetadata from Open Targets study data."""
        # Extract ancestry from LD population structure
        ld_pop = study_data.get('ldPopulationStructure', [])
        ancestry = [pop['ldPopulation'] for pop in ld_pop] if ld_pop else []

        return cls(
            accession_id=study_data['id'],
            trait=study_data.get('traitFromSource', 'Unknown'),
            sample_size=study_data.get('nSamples', 0),
            ancestry=ancestry,
            first_author=study_data.get('publicationFirstAuthor'),
            has_summary_stats=study_data.get('hasSumstats', False)
        )

    @staticmethod
    def _parse_sample_size(text: str) -> int:
        """Parse sample size from text description."""
        if not text:
            return 0
        # Extract numbers and sum them
        numbers = re.findall(r'(\d+(?:,\d+)*)', text)
        total = 0
        for num in numbers:
            total += int(num.replace(',', ''))
        return total


@dataclass
class Association:
    """A GWAS association between a variant and trait."""
    rs_id: str
    p_value: float
    beta: Optional[float] = None
    se: Optional[float] = None
    allele: Optional[str] = None
    mapped_genes: List[str] = field(default_factory=list)
    study_id: Optional[str] = None

    @property
    def log_p(self) -> float:
        """Return -log10(p-value)."""
        if self.p_value > 0:
            return -math.log10(self.p_value)
        return float('inf')


@dataclass
class MetaAnalysisResult:
    """Result of meta-analysis for a locus."""
    locus: str  # rs_id or gene name
    n_studies: int
    combined_beta: Optional[float]
    combined_se: Optional[float]
    combined_p_value: Optional[float]
    heterogeneity_i2: Optional[float]
    heterogeneity_p: Optional[float]
    studies: List[str]
    forest_plot_data: List[Dict]
    # combined_beta is an effect per copy of effect_allele on `scale`: a log odds
    # ratio when scale is ODDS_RATIO, otherwise a change in that unit of the
    # trait. skipped says of every other study why it was left out.
    effect_allele: Optional[str] = None
    scale: Optional[str] = None
    pooled_studies: List[str] = field(default_factory=list)
    skipped: Dict[str, str] = field(default_factory=dict)
    # What could not be checked, in words, e.g. a strand-ambiguous variant.
    caveats: List[str] = field(default_factory=list)
    # How combined_* were derived. "descriptive" = no formal effect-size pooling
    # was possible (fewer than two studies could be pooled), so combined_p is just the
    # smallest reported p (NOT a meta-analytic p) and I² is None.
    method: str = "descriptive"

    @property
    def is_significant(self) -> bool:
        """Check if combined p-value meets genome-wide significance (p < 5e-8)."""
        return self.combined_p_value is not None and self.combined_p_value < 5e-8

    @property
    def heterogeneity_level(self) -> Optional[str]:
        """Interpret heterogeneity I² statistic (None if I² not computable)."""
        if self.heterogeneity_i2 is None:
            return None
        if self.heterogeneity_i2 < 25:
            return "low"
        elif self.heterogeneity_i2 < 50:
            return "moderate"
        elif self.heterogeneity_i2 < 75:
            return "substantial"
        else:
            return "considerable"

    @property
    def interpretation(self) -> str:
        """Provide interpretation guidance."""
        parts = []
        if self.method == "descriptive":
            if self.is_significant:
                parts.append(f"Smallest reported {_p_text(self.combined_p_value)}")
            parts.append(
                "I² not computed: fewer than two studies give an effect with a CI "
                "for the same allele on one scale, so nothing was pooled "
                "(descriptive summary only)"
            )
        else:
            if self.scale == ODDS_RATIO:
                effect = f"odds ratio {math.exp(self.combined_beta):.2f}"
            else:
                effect = f"change of {self.combined_beta:+.4g} {self.scale}"
            parts.append(
                f"Pooled {effect} per copy of "
                f"{self.effect_allele}, {_p_text(self.combined_p_value)}, "
                f"from {len(self.pooled_studies)} of {self.n_studies} studies"
            )
            parts.append(f"{self.heterogeneity_level.capitalize()} heterogeneity (I²={self.heterogeneity_i2:.1f}%)")
            if self.heterogeneity_i2 > 50:
                parts.append("Consider ancestry-specific analysis")
        reasons = Counter(self.skipped.values())
        if reasons:
            parts.append(
                "Not pooled: "
                + ", ".join(f"{n} ({why})" for why, n in reasons.most_common())
            )
        parts.extend(self.caveats)
        return ". ".join(parts)


@dataclass
class ReplicationResult:
    """Result of replication analysis between discovery and replication studies."""
    locus: str
    discovery_p: float
    replication_p: float
    # Each beta is on its own study's scale, named by the scale beside it: a log
    # odds ratio, or a change in a unit of the trait. Two betas are comparable
    # only when the two scales are the same string.
    discovery_beta: Optional[float]
    replication_beta: Optional[float]
    replicated: bool
    # None when either study does not give a direction and an effect allele, or
    # when they give it for different alleles. A study that reported the
    # reverse-strand name of the same allele counts as a different allele here:
    # the variant's own alleles are not looked up per locus, so the answer is
    # None rather than a claim that could be the wrong way round.
    consistent_direction: Optional[bool]
    notes: str = ""
    discovery_scale: Optional[str] = None
    replication_scale: Optional[str] = None

    @property
    def replication_strength(self) -> str:
        """Classify replication strength."""
        if not self.replicated:
            return "Not replicated"
        if self.replication_p < 5e-8:
            return "Strong (genome-wide significant)"
        elif self.replication_p < 0.05:
            return "Nominal (p<0.05)"
        else:
            return "Weak"


@dataclass
class StudyComparisonResult:
    """Result of comparing multiple GWAS studies for the same trait."""
    trait: str
    n_studies: int
    studies: List[StudyMetadata]
    top_associations: List[Association]
    replicated_loci: List[str]
    novel_loci: List[str]
    heterogeneity_stats: Dict[str, float]

    def get_quality_summary(self) -> Dict[str, any]:
        """Summarize study quality metrics."""
        total_samples = sum(s.sample_size for s in self.studies)
        avg_sample_size = total_samples / len(self.studies) if self.studies else 0

        # Count ancestry diversity
        all_ancestries = set()
        for study in self.studies:
            all_ancestries.update(study.ancestry)

        # Count studies with summary stats
        with_sumstats = sum(1 for s in self.studies if s.has_summary_stats)

        return {
            "total_studies": self.n_studies,
            "total_samples": total_samples,
            "avg_sample_size": int(avg_sample_size),
            "max_sample_size": max((s.sample_size for s in self.studies), default=0),
            "ancestry_diversity": len(all_ancestries),
            "ancestries": list(all_ancestries),
            "studies_with_summary_stats": with_sumstats,
            "replication_rate": len(self.replicated_loci) / max(len(self.top_associations), 1)
        }


def compare_gwas_studies(
    tu,
    trait: str,
    min_sample_size: int = 5000,
    ancestry_filter: Optional[List[str]] = None,
    max_studies: int = 20
) -> StudyComparisonResult:
    """
    Compare all GWAS studies for a specific trait.

    Args:
        tu: ToolUniverse instance
        trait: Disease or trait name (e.g., "type 2 diabetes")
        min_sample_size: Minimum sample size filter (default: 5000)
        ancestry_filter: List of ancestries to include (e.g., ["European", "East Asian"])
        max_studies: Maximum number of studies to analyze (default: 20)

    Returns:
        StudyComparisonResult with comparison results

    Example:
        >>> from tooluniverse import ToolUniverse
        >>> tu = ToolUniverse()
        >>> tu.load_tools()
        >>> result = compare_gwas_studies(tu, "type 2 diabetes", min_sample_size=10000)
        >>> print(f"Analyzed {result.n_studies} studies")
        >>> print(f"Found {len(result.replicated_loci)} replicated loci")
    """
    # Search for studies
    print(f"Searching for {trait} studies...")
    studies_result = tu.run({
        "name": "gwas_search_studies",
        "arguments": {"disease_trait": trait, "size": max_studies}
    })

    if not studies_result.get("data"):
        return StudyComparisonResult(
            trait=trait,
            n_studies=0,
            studies=[],
            top_associations=[],
            replicated_loci=[],
            novel_loci=[],
            heterogeneity_stats={}
        )

    # Filter and parse studies
    studies = []
    for study_data in studies_result["data"]:
        study = StudyMetadata.from_gwas_catalog(study_data)

        # Apply filters
        if study.sample_size < min_sample_size:
            continue
        if ancestry_filter and not any(anc in " ".join(study.ancestry) for anc in ancestry_filter):
            continue

        studies.append(study)

    print(f"Found {len(studies)} studies meeting criteria")

    # Get associations from each study
    all_associations_by_locus = defaultdict(list)

    for study in studies[:10]:  # Limit to top 10 studies for API efficiency
        print(f"  Fetching associations for {study.accession_id}...")
        assoc_result = tu.run({
            "name": "gwas_get_associations_for_study",
            "arguments": {"accession_id": study.accession_id, "size": 10}
        })

        if assoc_result.get("data"):
            for assoc_data in assoc_result["data"]:
                snp_allele = assoc_data.get('snp_allele', [])
                if not snp_allele:
                    continue

                rs_id = snp_allele[0].get('rs_id')
                if not rs_id:
                    continue

                assoc = Association(
                    rs_id=rs_id,
                    p_value=assoc_data.get('p_value', 1.0),
                    beta=None,  # Parse if available
                    mapped_genes=assoc_data.get('mapped_genes', []),
                    study_id=study.accession_id
                )
                all_associations_by_locus[rs_id].append(assoc)

    # Identify replicated vs novel loci
    replicated_loci = [rs_id for rs_id, assocs in all_associations_by_locus.items() if len(assocs) >= 2]
    all_loci = list(all_associations_by_locus.keys())
    novel_loci = [rs_id for rs_id in all_loci if rs_id not in replicated_loci]

    # Get top associations (most significant)
    top_associations = []
    for rs_id, assocs in all_associations_by_locus.items():
        best_assoc = min(assocs, key=lambda a: a.p_value)
        top_associations.append(best_assoc)

    top_associations.sort(key=lambda a: a.p_value)

    print(f"Found {len(all_loci)} total loci, {len(replicated_loci)} replicated")

    return StudyComparisonResult(
        trait=trait,
        n_studies=len(studies),
        studies=studies,
        top_associations=top_associations[:20],
        replicated_loci=replicated_loci,
        novel_loci=novel_loci,
        heterogeneity_stats={}
    )


def meta_analyze_locus(
    tu,
    rs_id: str,
    trait: str
) -> MetaAnalysisResult:
    """
    Perform meta-analysis for a specific locus across studies.

    Pools (random effects) the studies that give an effect for the same allele
    on the same scale. Two scales are recognised, and never mixed: log odds
    ratios, and the change in a named unit of a continuous trait. The larger
    group is pooled and `scale` says which it was.

    Alleles are read on the forward strand, using the variant's own alleles from
    gwas_get_snp_by_id: a study that reported the reverse-strand name of one of
    them is pooled with the studies that named it forward, and a study whose
    allele is not the variant's on either strand is left out. A C/G or an A/T
    variant reads the same from both strands, so a study that used the other
    strand cannot be recognised at all; `caveats` says so when that is the case.

    Left out, each with its reason in `skipped`: effects given in units the
    Catalog does not name, no confidence interval, an unnamed effect allele,
    another allele than most studies give, another scale than the pooled one,
    and associations the Catalog marks as a haplotype or an interaction. An
    effect for another allele is not turned round: some SNPs have three alleles,
    so the other allele is not the complement of this one.

    Args:
        tu: ToolUniverse instance
        rs_id: SNP rs identifier (e.g., "rs7903146")
        trait: Disease or trait name

    Returns:
        MetaAnalysisResult with meta-analysis statistics

    Example:
        >>> result = meta_analyze_locus(tu, "rs7903146", "type 2 diabetes")
        >>> print(result.interpretation)  # what was pooled, and what was not
    """
    print(f"Meta-analyzing {rs_id} for {trait}...")

    # The strongest associations of this SNP. A well-studied SNP has hundreds,
    # and an unsorted page may hold none with this trait.
    assoc_result = tu.run({
        "name": "gwas_get_associations_for_snp",
        "arguments": {
            "rs_id": rs_id, "size": 200, "sort": "p_value", "direction": "asc"
        }
    })

    if not assoc_result.get("data"):
        return MetaAnalysisResult(
            locus=rs_id,
            n_studies=0,
            combined_beta=None,
            combined_se=None,
            combined_p_value=None,
            heterogeneity_i2=None,
            heterogeneity_p=None,
            studies=[],
            forest_plot_data=[]
        )

    # Filter associations for the target trait
    relevant_assocs = []
    for assoc_data in assoc_result["data"]:
        # Check if trait matches
        efo_traits = assoc_data.get('efo_traits', [])
        names = [t.get('efo_trait', '') for t in efo_traits]
        names += assoc_data.get('reported_trait', [])
        trait_match = any(trait.lower() in name.lower() for name in names)

        if trait_match:
            relevant_assocs.append(assoc_data)

    print(f"Found {len(relevant_assocs)} associations for {trait}")

    if len(relevant_assocs) < 2:
        # Need at least 2 studies for meta-analysis
        if len(relevant_assocs) == 1:
            p_val = relevant_assocs[0].get('p_value', 1.0)
            return MetaAnalysisResult(
                locus=rs_id,
                n_studies=1,
                combined_beta=None,
                combined_se=None,
                combined_p_value=p_val,
                heterogeneity_i2=None,
                heterogeneity_p=None,
                studies=[relevant_assocs[0].get('accession_id', 'Unknown')],
                forest_plot_data=[]
            )
        return MetaAnalysisResult(
            locus=rs_id,
            n_studies=0,
            combined_beta=None,
            combined_se=None,
            combined_p_value=None,
            heterogeneity_i2=None,
            heterogeneity_p=None,
            studies=[],
            forest_plot_data=[]
        )

    # One association per study: one with several (say, adjusted for BMI or not)
    # must not count twice. They are sorted by p-value; a usable one goes first.
    by_study: Dict[str, Dict] = {}
    for a in relevant_assocs:
        study = a.get('accession_id', 'Unknown')
        if study not in by_study or (
            _effect_size(by_study[study])[3] and not _effect_size(a)[3]
        ):
            by_study[study] = a

    # The variant's own alleles, so that a reported one can be put on the
    # forward strand and one that is not this variant's can be recognised.
    forward = _forward_alleles(tu, rs_id)
    caveats = []
    if forward is None:
        caveats.append(
            "The variant's own alleles could not be read from the Catalog, so a "
            "reported effect allele was taken as given: a study that used the "
            "reverse strand was counted as a different allele"
        )
    elif _strand_ambiguous(forward):
        caveats.append(
            f"{rs_id} reads the same from both strands ({'/'.join(sorted(forward))}), "
            "so a study that reported the other strand's allele cannot be told "
            "from one that reported the other allele; such a study would be "
            "pooled as though it agreed"
        )

    usable, skipped, forest_data = {}, {}, []
    for study, a in by_study.items():
        effect, se, scale, why_not = _effect_size(a)
        reported = _effect_allele(a, rs_id)
        note = ""
        if not _one_variant(a):
            skipped[study] = (
                "the Catalog marks this a haplotype or an interaction, so the "
                f"effect is not {rs_id}'s alone"
            )
        elif why_not:
            skipped[study] = why_not
        elif reported is None:
            skipped[study] = "effect allele not given"
        else:
            allele, note = _on_forward(reported, forward)
            if allele is None:
                skipped[study] = note
            else:
                usable[study] = (allele, effect, se, scale)
        forest_data.append({
            "study": study,
            "p_value": a.get('p_value', 1.0),
            "effect_allele": reported,
            "beta": effect,
            "se": se,
            "scale": scale,
            "note": note,
            "mapped_genes": a.get('mapped_genes', []),
        })

    # One pool per (allele, scale): an odds ratio and a change in mmol/L are not
    # the same quantity, and neither are effects for different alleles. The
    # largest pool is the one reported.
    pools = defaultdict(dict)
    for study, (allele, effect, se, scale) in usable.items():
        pools[(allele, scale)][study] = (effect, se)
    effect_allele = scale = None
    to_pool: Dict[str, Tuple[float, float]] = {}
    if pools:
        (effect_allele, scale), to_pool = max(
            pools.items(), key=lambda item: (len(item[1]), item[0][1] == ODDS_RATIO)
        )
    for study, (allele, _, _, study_scale) in usable.items():
        if allele != effect_allele:
            skipped[study] = f"effect given for {allele}, not {effect_allele}"
        elif study_scale != scale:
            skipped[study] = f"effect given in {study_scale}, not {scale}"

    pooled = None
    if len(to_pool) >= 2:
        answer = tu.run({
            "name": "MetaAnalysis_run",
            "arguments": {
                "method": "random",
                "studies": [
                    {"name": study, "effect_size": effect, "se": se}
                    for study, (effect, se) in to_pool.items()
                ],
            }
        })
        if answer.get("status") != "success":
            raise RuntimeError(f"MetaAnalysis_run: {answer.get('error')}")
        pooled = answer["data"]

    result = MetaAnalysisResult(
        locus=rs_id,
        n_studies=len(by_study),
        combined_beta=None,
        combined_se=None,
        # Without pooling: the smallest reported p, NOT a meta-analytic p.
        combined_p_value=min(a.get('p_value', 1.0) for a in relevant_assocs),
        heterogeneity_i2=None,
        heterogeneity_p=None,
        studies=list(by_study),
        forest_plot_data=forest_data,
        effect_allele=effect_allele,
        scale=scale,
        skipped=skipped,
        caveats=caveats,
    )
    if pooled:
        result.combined_beta = pooled["pooled_effect"]
        result.combined_se = pooled["pooled_se"]
        result.combined_p_value = pooled["pooled_p_value"]
        result.heterogeneity_i2 = pooled["heterogeneity"]["I_squared"]
        result.heterogeneity_p = pooled["heterogeneity"].get("Q_p_value")
        result.pooled_studies = list(to_pool)
        result.method = (
            "random effects (DerSimonian-Laird), "
            + ("log odds ratios" if scale == ODDS_RATIO else scale)
        )
    return result


def assess_replication(
    tu,
    trait: str,
    discovery_study_id: str,
    replication_study_id: str,
    p_threshold: float = 0.05
) -> List[ReplicationResult]:
    """
    Assess replication of findings between discovery and replication studies.

    Args:
        tu: ToolUniverse instance
        trait: Disease or trait name
        discovery_study_id: Discovery study accession ID
        replication_study_id: Replication study accession ID
        p_threshold: P-value threshold for replication (default: 0.05)

    Returns:
        List of ReplicationResult objects

    Example:
        >>> results = assess_replication(tu, "type 2 diabetes",
        ...                              "GCST000392", "GCST000393")
        >>> for r in results:
        ...     print(f"{r.locus}: {r.replication_strength}")
    """
    print(f"Assessing replication: {discovery_study_id} -> {replication_study_id}")

    # Get discovery associations
    disc_result = tu.run({
        "name": "gwas_get_associations_for_study",
        "arguments": {"accession_id": discovery_study_id, "size": 50}
    })

    # Get replication associations
    repl_result = tu.run({
        "name": "gwas_get_associations_for_study",
        "arguments": {"accession_id": replication_study_id, "size": 100}
    })

    if not disc_result.get("data") or not repl_result.get("data"):
        return []

    # Build lookup for replication associations
    repl_by_snp = {}
    for assoc in repl_result["data"]:
        snp_allele = assoc.get('snp_allele', [])
        if snp_allele:
            rs_id = snp_allele[0].get('rs_id')
            if rs_id:
                repl_by_snp[rs_id] = assoc

    # Check each discovery association
    results = []
    for disc_assoc in disc_result["data"]:
        snp_allele = disc_assoc.get('snp_allele', [])
        if not snp_allele:
            continue

        rs_id = snp_allele[0].get('rs_id')
        if not rs_id:
            continue

        disc_p = disc_assoc.get('p_value', 1.0)

        # Check if replicated
        if rs_id in repl_by_snp:
            repl_assoc = repl_by_snp[rs_id]
            repl_p = repl_assoc.get('p_value', 1.0)

            replicated = repl_p < p_threshold
            directions = _direction(disc_assoc), _direction(repl_assoc)
            alleles = (
                _effect_allele(disc_assoc, rs_id),
                _effect_allele(repl_assoc, rs_id),
            )
            consistent_direction = None
            if (
                _one_variant(disc_assoc)
                and _one_variant(repl_assoc)
                and None not in directions + alleles
                and alleles[0] == alleles[1]
            ):
                consistent_direction = directions[0] == directions[1]

            disc_effect, _, disc_scale, _ = _effect_size(disc_assoc)
            repl_effect, _, repl_scale, _ = _effect_size(repl_assoc)
            result = ReplicationResult(
                locus=rs_id,
                discovery_p=disc_p,
                replication_p=repl_p,
                discovery_beta=disc_effect,
                replication_beta=repl_effect,
                replicated=replicated,
                consistent_direction=consistent_direction,
                notes="Replicated" if replicated else "Not replicated",
                discovery_scale=disc_scale,
                replication_scale=repl_scale,
            )
        else:
            result = ReplicationResult(
                locus=rs_id,
                discovery_p=disc_p,
                replication_p=1.0,
                discovery_beta=None,
                replication_beta=None,
                replicated=False,
                consistent_direction=None,
                notes="Not tested in replication study"
            )

        results.append(result)

    print(f"Found {len(results)} loci, {sum(1 for r in results if r.replicated)} replicated")
    return results


def get_study_quality_metrics(study: StudyMetadata) -> Dict[str, any]:
    """
    Calculate quality metrics for a GWAS study.

    Args:
        study: StudyMetadata object

    Returns:
        Dictionary of quality metrics

    Example:
        >>> metrics = get_study_quality_metrics(study)
        >>> print(f"Statistical power: {metrics['power_score']}")
        >>> print(f"Quality tier: {metrics['tier']}")
    """
    metrics = {}

    # Sample size score (log scale)
    if study.sample_size > 0:
        metrics["sample_size_score"] = min(10, math.log10(study.sample_size))
    else:
        metrics["sample_size_score"] = 0

    # Statistical power estimate (simplified)
    if study.sample_size >= 100000:
        metrics["power_score"] = "high"
    elif study.sample_size >= 10000:
        metrics["power_score"] = "moderate"
    else:
        metrics["power_score"] = "low"

    # Ancestry diversity
    metrics["ancestry_count"] = len(study.ancestry)
    metrics["is_multi_ancestry"] = len(study.ancestry) > 1

    # Data availability
    metrics["has_summary_stats"] = study.has_summary_stats

    # Overall quality tier
    if study.sample_size >= 50000 and study.has_summary_stats:
        metrics["tier"] = "Tier 1 (High quality)"
    elif study.sample_size >= 10000:
        metrics["tier"] = "Tier 2 (Moderate quality)"
    else:
        metrics["tier"] = "Tier 3 (Limited sample size)"

    return metrics


# Example usage
if __name__ == "__main__":
    from tooluniverse import ToolUniverse

    tu = ToolUniverse()
    tu.load_tools()

    print("="*80)
    print("GWAS STUDY DEEP DIVE & META-ANALYSIS")
    print("="*80)

    # Example 1: Compare T2D studies
    print("\n1. Comparing Type 2 Diabetes Studies")
    print("-" * 80)
    result = compare_gwas_studies(tu, "type 2 diabetes", min_sample_size=10000, max_studies=10)
    quality = result.get_quality_summary()
    print(f"\nSummary:")
    print(f"  Studies analyzed: {result.n_studies}")
    print(f"  Total samples: {quality['total_samples']:,}")
    print(f"  Ancestry diversity: {quality['ancestry_diversity']} populations")
    print(f"  Top loci: {len(result.top_associations)}")
    print(f"  Replicated loci: {len(result.replicated_loci)}")

    # Example 2: Meta-analyze TCF7L2 locus
    print("\n2. Meta-analyzing TCF7L2 (rs7903146) for T2D")
    print("-" * 80)
    meta_result = meta_analyze_locus(tu, "rs7903146", "type 2 diabetes")
    print(f"\nResults:")
    print(f"  Studies: {meta_result.n_studies}")
    print(f"  Combined p-value: {meta_result.combined_p_value:.2e}" if meta_result.combined_p_value else "  No data")
    print(f"  Interpretation: {meta_result.interpretation}")
