"""Normalize case IDs for matching across different RFP formats."""

import re


def normalize_case_id(case_id: str) -> str:
    """Normalize a case ID for consistent matching.

    Handles variations like:
      - "TS 38.508-1 / 5.3.1.1" vs "TS38.508-1-5.3.1.1"
      - Leading/trailing whitespace
      - Case insensitivity
    """
    if not case_id:
        return ""
    s = case_id.strip().upper()
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[/\\|]", "-", s)
    s = re.sub(r"-+", "-", s)
    s = s.strip("-")
    return s


def extract_base_id(case_id: str) -> str:
    """Extract the base ID without version suffixes for fuzzy matching.

    E.g., "TS38.508-1-5.3.1.1_V2" -> "TS38.508-1-5.3.1.1"
    """
    normalized = normalize_case_id(case_id)
    normalized = re.sub(r"_V\d+$", "", normalized)
    normalized = re.sub(r"-REV\d+$", "", normalized)
    return normalized
