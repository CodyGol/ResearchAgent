"""Claim text normalization for deduplication (preserves negation and qualifiers)."""

import hashlib
import re
import unicodedata


def normalize_claim_for_dedup(
    text: str,
    temporal_scope: str | None = None,
    geographic_scope: str | None = None,
) -> str:
    """
    Normalize claim text for conservative exact duplicate detection.

    Safe transforms only:
    - Unicode NFKC
    - lowercase
    - trim / collapse whitespace
    - normalize quote variants
    - strip trailing sentence punctuation (.!?)

    Preserves negation, numbers, units, comparatives, and internal punctuation.
    """
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.lower().strip()
    normalized = re.sub(r"\s+", " ", normalized)
    # Normalize quote variants (non-semantic)
    normalized = normalized.replace("'", "'").replace("'", "'")
    normalized = normalized.replace(""", '"').replace(""", '"')
    # Trailing sentence punctuation only — keeps "v1.0", "$10", "10%" intact
    normalized = re.sub(r"[.!?]+$", "", normalized).strip()
    parts = [normalized]
    if temporal_scope:
        parts.append(f"t:{temporal_scope.lower().strip()}")
    if geographic_scope:
        parts.append(f"g:{geographic_scope.lower().strip()}")
    return "|".join(parts)


def claim_fingerprint(
    research_run_id: int,
    normalized_key: str,
) -> str:
    """Stable fingerprint for idempotent claim persistence within a run."""
    return hashlib.sha256(f"{research_run_id}:{normalized_key}".encode()).hexdigest()


def token_jaccard_similarity(a: str, b: str) -> float:
    """Jaccard similarity on word tokens — used for conservative semantic dedup."""
    tokens_a = set(a.lower().split())
    tokens_b = set(b.lower().split())
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    union = tokens_a | tokens_b
    return len(intersection) / len(union)
