"""Parse Word (docx) RFP documents."""

import re
from pathlib import Path
from typing import Optional

from docx import Document
from docx.table import Table

from rfp_agent.models import CaseRecord
from rfp_agent.parser.template_loader import TemplateConfig


class WordParser:
    """Parse a Word RFP document using a template configuration."""

    def __init__(self, file_path: Path, template: TemplateConfig):
        self.file_path = Path(file_path)
        self.template = template
        self._doc: Optional[Document] = None

    def open(self):
        self._doc = Document(str(self.file_path))

    def parse(self) -> list[CaseRecord]:
        if self._doc is None:
            self.open()

        records = []
        records.extend(self._parse_tables())
        if not records:
            records.extend(self._parse_paragraphs())
        return records

    def _parse_tables(self) -> list[CaseRecord]:
        """Extract cases from Word tables."""
        records = []
        for table in self._doc.tables:
            table_records = self._parse_single_table(table)
            records.extend(table_records)
        return records

    def _parse_single_table(self, table: Table) -> list[CaseRecord]:
        if len(table.rows) < 2:
            return []

        header_cells = [cell.text.strip().lower() for cell in table.rows[0].cells]
        col_map = self._map_table_columns(header_cells)

        if "case_id" not in col_map:
            return []

        records = []
        for row_idx, row in enumerate(table.rows[1:], start=2):
            cells = [cell.text.strip() for cell in row.cells]
            case_id_col = col_map.get("case_id")
            if case_id_col is None or case_id_col >= len(cells):
                continue

            case_id = cells[case_id_col]
            if not case_id:
                continue

            def get_cell(key):
                idx = col_map.get(key)
                if idx is not None and idx < len(cells):
                    return cells[idx]
                return ""

            record = CaseRecord(
                case_id=case_id,
                requirement_text=get_cell("requirement"),
                operator=self.template.operator,
                region=self.template.region,
                category=get_cell("category"),
                response_status=get_cell("response_status"),
                response_detail=get_cell("response_detail"),
                spec_reference=get_cell("spec_reference"),
                source_file=self.file_path.name,
                row_index=row_idx,
                extra={"table_row": row_idx},
            )
            records.append(record)
        return records

    def _map_table_columns(self, headers: list[str]) -> dict[str, int]:
        """Map template column names to table column indices."""
        col_map = {}
        cols = self.template.columns

        field_names = {
            "case_id": cols.case_id,
            "requirement": cols.requirement,
            "response_status": cols.response_status,
            "response_detail": cols.response_detail,
            "category": cols.category,
            "spec_reference": cols.spec_reference,
        }

        for field, col_name in field_names.items():
            if not col_name:
                continue
            target = col_name.strip().lower()
            for i, h in enumerate(headers):
                if h == target or target in h:
                    col_map[field] = i
                    break
        return col_map

    def _parse_paragraphs(self) -> list[CaseRecord]:
        """Extract cases from paragraph text using regex patterns."""
        word_config = self.template.word
        pattern_str = word_config.get("case_pattern", r"^[\d]+\.[\d]+")
        pattern = re.compile(pattern_str, re.MULTILINE)

        records = []
        full_text = "\n".join(p.text for p in self._doc.paragraphs)
        matches = list(pattern.finditer(full_text))

        for i, match in enumerate(matches):
            case_id = match.group(0).strip()
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(full_text)
            body = full_text[start:end].strip()

            record = CaseRecord(
                case_id=case_id,
                requirement_text=body[:500],
                operator=self.template.operator,
                region=self.template.region,
                source_file=self.file_path.name,
                row_index=i + 1,
            )
            records.append(record)
        return records

    @property
    def document(self):
        return self._doc

    def close(self):
        self._doc = None
