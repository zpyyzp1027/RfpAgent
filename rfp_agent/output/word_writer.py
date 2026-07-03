"""Write match results back into Word RFP files."""

import shutil
from pathlib import Path
from typing import Optional

from docx import Document
from docx.shared import RGBColor

from rfp_agent.models import MatchResult, MatchLevel
from rfp_agent.parser.template_loader import TemplateConfig
from rfp_agent.engine.confidence import confidence_label


_COLOR_MAP = {
    MatchLevel.EXACT: RGBColor(0x00, 0x80, 0x00),
    MatchLevel.FUZZY_ID: RGBColor(0xFF, 0xA5, 0x00),
    MatchLevel.SEMANTIC_HIGH: RGBColor(0xFF, 0xA5, 0x00),
    MatchLevel.SEMANTIC_MID: RGBColor(0xFF, 0x45, 0x00),
    MatchLevel.LLM_INFERRED: RGBColor(0xFF, 0x45, 0x00),
    MatchLevel.NEW_CASE: RGBColor(0xFF, 0x00, 0x00),
}


class WordWriter:
    """Write match results back into a Word RFP file."""

    def __init__(
        self,
        source_path: Path,
        output_path: Path,
        template: TemplateConfig,
    ):
        self.source_path = Path(source_path)
        self.output_path = Path(output_path)
        self.template = template

    def write(self, results: list[MatchResult]) -> Path:
        shutil.copy2(self.source_path, self.output_path)
        doc = Document(str(self.output_path))

        results_by_row = {r.source_case.row_index: r for r in results if r.source_case.row_index}

        cols = self.template.columns
        for table in doc.tables:
            if len(table.rows) < 2:
                continue

            headers = [c.text.strip().lower() for c in table.rows[0].cells]
            status_col = self._find_col(headers, cols.response_status)
            detail_col = self._find_col(headers, cols.response_detail)

            if status_col is None and detail_col is None:
                continue

            for row_idx, row in enumerate(table.rows[1:], start=2):
                result = results_by_row.get(row_idx)
                if not result or not result.matched_case:
                    continue

                color = _COLOR_MAP.get(result.match_level, RGBColor(0, 0, 0))

                if status_col is not None and status_col < len(row.cells):
                    cell = row.cells[status_col]
                    cell.text = result.matched_case.response_status
                    for p in cell.paragraphs:
                        for run in p.runs:
                            run.font.color.rgb = color

                if detail_col is not None and detail_col < len(row.cells):
                    cell = row.cells[detail_col]
                    detail = result.matched_case.response_detail
                    tag = f"[{confidence_label(result.confidence)}] "
                    cell.text = tag + detail
                    for p in cell.paragraphs:
                        for run in p.runs:
                            run.font.color.rgb = color

        doc.save(str(self.output_path))
        return self.output_path

    def _find_col(self, headers: list[str], col_name: str) -> Optional[int]:
        if not col_name:
            return None
        target = col_name.strip().lower()
        for i, h in enumerate(headers):
            if h == target or target in h:
                return i
        return None
