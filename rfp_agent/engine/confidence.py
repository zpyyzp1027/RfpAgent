"""Confidence scoring for match results."""

from rfp_agent.models import MatchLevel


CONFIDENCE_MAP = {
    MatchLevel.EXACT: 1.0,
    MatchLevel.FUZZY_ID: 0.85,
    MatchLevel.SEMANTIC_HIGH: 0.7,
    MatchLevel.SEMANTIC_MID: 0.5,
    MatchLevel.SEMANTIC_REF: 0.35,
    MatchLevel.LLM_INFERRED: 0.3,
    MatchLevel.NEW_CASE: 0.0,
}


def compute_confidence(match_level: MatchLevel, similarity: float = 0.0) -> float:
    """Compute confidence score based on match level and similarity."""
    base = CONFIDENCE_MAP.get(match_level, 0.0)
    if match_level in (MatchLevel.SEMANTIC_HIGH, MatchLevel.SEMANTIC_MID, MatchLevel.SEMANTIC_REF):
        return base * similarity
    return base


def confidence_label(confidence: float) -> str:
    if confidence >= 0.9:
        return "AUTO"
    if confidence >= 0.7:
        return "HIGH"
    if confidence >= 0.5:
        return "REVIEW"
    if confidence > 0:
        return "LOW"
    return "NEW"
