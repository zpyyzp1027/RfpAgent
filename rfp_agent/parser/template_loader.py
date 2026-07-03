"""Load and validate operator template configurations."""

from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

import yaml

from rfp_agent.config import TEMPLATES_DIR


@dataclass
class ColumnMapping:
    case_id: str
    requirement: str
    response_status: str
    response_detail: str
    category: str = ""
    spec_reference: str = ""


@dataclass
class TemplateConfig:
    operator: str
    region: str
    format: str
    header_row: int
    columns: ColumnMapping
    sheet_name: Optional[str] = None
    sheets: list[str] = field(default_factory=list)
    word: dict = field(default_factory=dict)

    @property
    def is_excel(self) -> bool:
        return self.format == "excel"

    @property
    def is_word(self) -> bool:
        return self.format == "word"


def load_template(name: str, templates_dir: Optional[Path] = None) -> TemplateConfig:
    """Load a template by name (without .yaml extension)."""
    dir_ = templates_dir or TEMPLATES_DIR
    path = dir_ / f"{name}.yaml"
    if not path.exists():
        available = [p.stem for p in dir_.glob("*.yaml") if not p.stem.startswith("_")]
        raise FileNotFoundError(
            f"Template '{name}' not found at {path}. "
            f"Available: {', '.join(available)}"
        )

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    cols = data.get("columns", {})
    col_mapping = ColumnMapping(
        case_id=cols.get("case_id", ""),
        requirement=cols.get("requirement", ""),
        response_status=cols.get("response_status", ""),
        response_detail=cols.get("response_detail", ""),
        category=cols.get("category", ""),
        spec_reference=cols.get("spec_reference", ""),
    )

    if not col_mapping.case_id or not col_mapping.requirement:
        raise ValueError(
            f"Template '{name}' must define columns.case_id and columns.requirement"
        )

    return TemplateConfig(
        operator=data.get("operator", name),
        region=data.get("region", ""),
        format=data.get("format", "excel"),
        header_row=data.get("header_row", 1),
        columns=col_mapping,
        sheet_name=data.get("sheet_name"),
        sheets=data.get("sheets", []),
        word=data.get("word", {}),
    )


def list_templates(templates_dir: Optional[Path] = None) -> list[str]:
    """List available template names."""
    dir_ = templates_dir or TEMPLATES_DIR
    return sorted(p.stem for p in dir_.glob("*.yaml") if not p.stem.startswith("_"))
