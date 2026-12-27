"""
MS/MS Spectral Similarity Tool

Score the similarity of two caller-supplied tandem mass spectra (peak lists of
m/z and intensity) locally and deterministically, with no network call and no
reference library:

- cosine:          classic cosine / dot-product similarity with m/z-tolerant
                   peak alignment (the score used by most library searches).
- modified_cosine: GNPS modified cosine - also aligns fragment peaks that are
                   shifted by the precursor-mass difference, so related
                   compounds (analogues, adducts) score highly.
- entropy:         spectral entropy similarity (Li et al., Nat. Methods 2021),
                   with that paper's intensity weighting for spectra of entropy
                   below 3; the unweighted score is returned beside it.

This is the scoring primitive that library tools (MassBank, GNPS, MoNA) use
internally but do not expose for arbitrary spectra: use it to compare an
experimental spectrum against any reference spectrum you already hold (e.g. one
fetched from MoNA_get_spectrum), an in-silico prediction, or another sample.

Every number is a function of the caller's own peaks and textbook mathematics;
no model of ours is assumed. Stdlib only.
"""

import math
from typing import Any, Dict, List, Optional, Tuple

from .base_tool import BaseTool
from .tool_registry import register_tool


@register_tool("SpectralMatchTool")
class SpectralMatchTool(BaseTool):
    """Local MS/MS spectral similarity: cosine, modified cosine, spectral entropy."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}
        handlers = {
            "cosine": self._cosine,
            "modified_cosine": self._modified_cosine,
            "entropy": self._entropy,
        }
        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(handlers.keys()),
            }
        try:
            return handler(arguments)
        except Exception as e:  # errors are values, never raised
            return {"status": "error", "error": f"Calculation failed: {e}"}

    # ------------------------------------------------------------------
    # Parsing / preprocessing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_peaks(
        arguments: Dict[str, Any], key: str
    ) -> Tuple[Optional[List[Tuple[float, float]]], Optional[Dict[str, Any]]]:
        """Parse a peak list given as [[mz, intensity], ...] or [{mz, intensity}, ...]."""
        raw = arguments.get(key)
        if raw is None:
            return None, {
                "status": "error",
                "error": f"Missing required parameter: {key}",
            }
        if not isinstance(raw, (list, tuple)) or len(raw) == 0:
            return None, {
                "status": "error",
                "error": f"{key} must be a non-empty list of [m/z, intensity] peaks.",
            }
        peaks: List[Tuple[float, float]] = []
        for i, p in enumerate(raw):
            try:
                if isinstance(p, dict):
                    mz = float(p["mz"])
                    inten = float(p.get("intensity", p.get("int")))
                else:
                    mz = float(p[0])
                    inten = float(p[1])
            except (KeyError, IndexError, TypeError, ValueError):
                return None, {
                    "status": "error",
                    "error": f"{key}[{i}] must be [m/z, intensity] or {{'mz','intensity'}} (got {p!r}).",
                }
            if mz <= 0 or inten < 0 or math.isnan(mz) or math.isnan(inten):
                return None, {
                    "status": "error",
                    "error": f"{key}[{i}] needs m/z > 0 and intensity >= 0 (got mz={mz}, intensity={inten}).",
                }
            if inten > 0:
                peaks.append((mz, inten))
        if not peaks:
            return None, {
                "status": "error",
                "error": f"{key} has no peak with positive intensity.",
            }
        peaks.sort(key=lambda x: x[0])
        return peaks, None

    @staticmethod
    def _tolerance(
        arguments,
    ) -> Tuple[Optional[float], Optional[float], Optional[Dict[str, Any]]]:
        """Return (tol_da, tol_ppm) with a default of 0.02 Da; one of them is None."""
        ppm = arguments.get("tolerance_ppm")
        if ppm is not None:
            try:
                ppm = float(ppm)
            except (TypeError, ValueError):
                return (
                    None,
                    None,
                    {"status": "error", "error": "tolerance_ppm must be a number."},
                )
            if ppm <= 0:
                return (
                    None,
                    None,
                    {"status": "error", "error": "tolerance_ppm must be > 0."},
                )
            return None, ppm, None
        tol = arguments.get("tolerance", 0.02)
        try:
            tol = float(tol)
        except (TypeError, ValueError):
            return (
                None,
                None,
                {"status": "error", "error": "tolerance must be a number (Da)."},
            )
        if tol <= 0:
            return None, None, {"status": "error", "error": "tolerance must be > 0."}
        return tol, None, None

    @staticmethod
    def _within(
        mz1: float, mz2: float, tol_da: Optional[float], tol_ppm: Optional[float]
    ) -> bool:
        if tol_ppm is not None:
            allowed = mz1 * tol_ppm / 1e6
        else:
            allowed = tol_da
        return abs(mz1 - mz2) <= allowed

    @classmethod
    def _greedy_align(
        cls,
        peaks1: List[Tuple[float, float]],
        peaks2: List[Tuple[float, float]],
        tol_da: Optional[float],
        tol_ppm: Optional[float],
        shift: float = 0.0,
        allow_direct: bool = True,
    ) -> List[Tuple[int, int]]:
        """Greedy one-to-one peak matching, best (intensity-product) pairs first.

        A peak in spec1 at m/z x may match a peak in spec2 at m/z y when
        |x - y| <= tol (direct) or |x - (y + shift)| <= tol (precursor-shifted).
        """
        candidates = []
        for i, (mz1, in1) in enumerate(peaks1):
            for j, (mz2, in2) in enumerate(peaks2):
                direct = allow_direct and cls._within(mz1, mz2, tol_da, tol_ppm)
                shifted = shift != 0.0 and cls._within(
                    mz1, mz2 + shift, tol_da, tol_ppm
                )
                if direct or shifted:
                    candidates.append((in1 * in2, i, j))
        candidates.sort(reverse=True)
        used1, used2 = set(), set()
        matches = []
        for _, i, j in candidates:
            if i in used1 or j in used2:
                continue
            used1.add(i)
            used2.add(j)
            matches.append((i, j))
        return matches

    # ------------------------------------------------------------------
    # Cosine / dot-product
    # ------------------------------------------------------------------

    def _cosine(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self._cosine_like(arguments, shift=0.0, modified=False)

    def _modified_cosine(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        p1, err = self._num(arguments, "precursor_mz1")
        if err:
            return err
        p2, err = self._num(arguments, "precursor_mz2")
        if err:
            return err
        return self._cosine_like(arguments, shift=p1 - p2, modified=True)

    @staticmethod
    def _num(arguments, name):
        v = arguments.get(name)
        if v is None:
            return None, {
                "status": "error",
                "error": f"Missing required parameter: {name}",
            }
        try:
            return float(v), None
        except (TypeError, ValueError):
            return None, {
                "status": "error",
                "error": f"{name} must be a number (got {v!r}).",
            }

    def _cosine_like(
        self, arguments: Dict[str, Any], shift: float, modified: bool
    ) -> Dict[str, Any]:
        peaks1, err = self._parse_peaks(arguments, "spectrum1")
        if err:
            return err
        peaks2, err = self._parse_peaks(arguments, "spectrum2")
        if err:
            return err
        tol_da, tol_ppm, err = self._tolerance(arguments)
        if err:
            return err

        try:
            mz_power = float(arguments.get("mz_power", 0.0))
            int_power = float(arguments.get("intensity_power", 1.0))
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "mz_power and intensity_power must be numbers.",
            }

        def weight(mz, inten):
            return (mz**mz_power) * (inten**int_power)

        w1 = [weight(mz, inten) for mz, inten in peaks1]
        w2 = [weight(mz, inten) for mz, inten in peaks2]
        norm1 = math.sqrt(sum(w * w for w in w1))
        norm2 = math.sqrt(sum(w * w for w in w2))
        if norm1 == 0 or norm2 == 0:
            return {
                "status": "error",
                "error": "A spectrum has zero weighted intensity.",
            }

        matches = self._greedy_align(
            peaks1, peaks2, tol_da, tol_ppm, shift=shift, allow_direct=True
        )
        numer = sum(w1[i] * w2[j] for i, j in matches)
        score = numer / (norm1 * norm2)

        matched_peaks = [
            {
                "mz1": round(peaks1[i][0], 6),
                "mz2": round(peaks2[j][0], 6),
                "shifted": bool(
                    not self._within(peaks1[i][0], peaks2[j][0], tol_da, tol_ppm)
                ),
            }
            for i, j in sorted(matches, key=lambda m: peaks1[m[0]][0])
        ]
        data = {
            "score": round(min(max(score, 0.0), 1.0), 6),
            "matched_peaks": len(matches),
            "n_peaks_spectrum1": len(peaks1),
            "n_peaks_spectrum2": len(peaks2),
            "matches": matched_peaks,
        }
        if modified:
            data["precursor_mass_shift"] = round(shift, 6)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Spectral entropy similarity (Li et al., Nat. Methods 2021)
    # ------------------------------------------------------------------

    def _entropy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        peaks1, err = self._parse_peaks(arguments, "spectrum1")
        if err:
            return err
        peaks2, err = self._parse_peaks(arguments, "spectrum2")
        if err:
            return err
        tol_da, tol_ppm, err = self._tolerance(arguments)
        if err:
            return err

        # Normalize each spectrum to a probability distribution over its peaks.
        s1 = sum(inten for _, inten in peaks1)
        s2 = sum(inten for _, inten in peaks2)
        p1 = [(mz, inten / s1) for mz, inten in peaks1]
        p2 = [(mz, inten / s2) for mz, inten in peaks2]

        h_a = self._shannon([p for _, p in p1])
        h_b = self._shannon([p for _, p in p2])

        matches = self._greedy_align(peaks1, peaks2, tol_da, tol_ppm)
        h_ab, unweighted = self._entropy_similarity(
            [p for _, p in p1], [p for _, p in p2], matches
        )
        w1 = self._entropy_weighted([p for _, p in p1], h_a)
        w2 = self._entropy_weighted([p for _, p in p2], h_b)
        _, weighted = self._entropy_similarity(w1, w2, matches)
        return {
            "status": "success",
            "data": {
                "score": round(min(max(weighted, 0.0), 1.0), 6),
                "unweighted_score": round(min(max(unweighted, 0.0), 1.0), 6),
                "entropy_spectrum1": round(h_a, 6),
                "entropy_spectrum2": round(h_b, 6),
                "entropy_merged": round(h_ab, 6),
                "matched_peaks": len(matches),
                "n_peaks_spectrum1": len(peaks1),
                "n_peaks_spectrum2": len(peaks2),
                "note": (
                    "score uses the intensity weighting of Li et al. 2021 "
                    "(intensity ** (0.25 + 0.25 * entropy) when a spectrum's "
                    "entropy is below 3); unweighted_score does not. The three "
                    "entropies are of the unweighted spectra. Peaks are used as "
                    "given: the published pipeline also merges peaks within the "
                    "tolerance and drops those under 1% of the base peak."
                ),
            },
        }

    @classmethod
    def _entropy_weighted(cls, probs: List[float], entropy: float) -> List[float]:
        """Li et al. 2021 intensity weighting; a spectrum of entropy >= 3 is unchanged."""
        if entropy >= 3.0:
            return probs
        powered = [p ** (0.25 + 0.25 * entropy) for p in probs]
        total = sum(powered)
        return [p / total for p in powered]

    @classmethod
    def _entropy_similarity(
        cls, p1: List[float], p2: List[float], matches: List[Tuple[int, int]]
    ) -> Tuple[float, float]:
        """(entropy of the merged spectrum, 1 - (2*H_merged - H_1 - H_2) / ln 4)."""
        # Matched peaks add their probabilities, unmatched peaks carry through;
        # then renormalize (total was 2).
        matched1 = {i for i, _ in matches}
        matched2 = {j for _, j in matches}
        merged = [p1[i] + p2[j] for i, j in matches]
        merged += [p1[i] for i in range(len(p1)) if i not in matched1]
        merged += [p2[j] for j in range(len(p2)) if j not in matched2]
        total = sum(merged)
        merged = [m / total for m in merged]
        h_ab = cls._shannon(merged)

        spread = 2.0 * h_ab - cls._shannon(p1) - cls._shannon(p2)
        return h_ab, 1.0 - spread / math.log(4.0)

    @staticmethod
    def _shannon(probs: List[float]) -> float:
        return -sum(p * math.log(p) for p in probs if p > 0)
