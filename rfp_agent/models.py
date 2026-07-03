"""Core data models shared across all modules."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class MatchLevel(Enum):
    EXACT = "exact"
    FUZZY_ID = "fuzzy_id"
    SEMANTIC_HIGH = "semantic_high"
    SEMANTIC_MID = "semantic_mid"
    SEMANTIC_REF = "semantic_ref"
    LLM_INFERRED = "llm_inferred"
    NEW_CASE = "new_case"


class ResponseStatus(Enum):
    SUPPORTED = "Supported"
    PARTIALLY_SUPPORTED = "Partially Supported"
    NOT_SUPPORTED = "Not Supported"
    PLANNED = "Planned"
    NOT_APPLICABLE = "Not Applicable"
    UNKNOWN = "Unknown"


@dataclass
class CaseRecord:
    """A single requirement/test case from an RFP document."""
    case_id: str
    requirement_text: str
    operator: str = ""
    region: str = ""
    category: str = ""
    response_status: str = ""
    response_detail: str = ""
    spec_reference: str = ""
    source_file: str = ""
    row_index: Optional[int] = None
    extra: dict = field(default_factory=dict)


@dataclass
class MatchResult:
    """Result of matching a case against the knowledge base."""
    source_case: CaseRecord
    matched_case: Optional[CaseRecord]
    match_level: MatchLevel
    confidence: float
    similarity_score: Optional[float] = None
    notes: str = ""

    @property
    def needs_review(self) -> bool:
        return self.match_level in (
            MatchLevel.SEMANTIC_MID,
            MatchLevel.SEMANTIC_REF,
            MatchLevel.LLM_INFERRED,
            MatchLevel.NEW_CASE,
        )

    @property
    def confidence_stars(self) -> str:
        filled = round(self.confidence * 5)
        return "★" * filled + "☆" * (5 - filled)
