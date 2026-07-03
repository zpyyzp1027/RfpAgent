"""Parser selection helpers for RFP documents."""

from pathlib import Path
from typing import Protocol

from rfp_agent.models import CaseRecord
from rfp_agent.parser.excel_parser import ExcelParser, SoftBankParser
from rfp_agent.parser.template_loader import TemplateConfig
from rfp_agent.parser.word_parser import WordParser


ROW_BASED_CASE_ID = "__row_based__"


class RfpParser(Protocol):
    """Common parser shape used by the answer pipeline."""

    def open(self):
        ...

    def parse(self) -> list[CaseRecord]:
        ...

    def close(self):
        ...


def create_parser(file_path: Path, template: TemplateConfig) -> RfpParser:
    """Create the parser that matches the template and document type."""
    path = Path(file_path)
    if template.is_word or path.suffix.lower() == ".docx":
        return WordParser(path, template)
    if template.columns.case_id == ROW_BASED_CASE_ID:
        return SoftBankParser(path, template)
    return ExcelParser(path, template)


def parser_header_row(parser: RfpParser, template: TemplateConfig) -> int:
    """Return the parser header row when available."""
    return getattr(parser, "header_row", template.header_row)


def parser_column_map(parser: RfpParser) -> dict:
    """Return the parser column map when available."""
    return getattr(parser, "column_map", {})
