"""Write match results back into Excel RFP files."""

import shutil
from pathlib import Path
from typing import Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from rfp_agent.models import MatchResult, MatchLevel
from rfp_agent.parser.template_loader import TemplateConfig
from rfp_agent.engine.confidence import confidence_label


_FILL_EXACT = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")      # green
_FILL_FUZZY = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")      # yellow
_FILL_SEMANTIC = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")    # pink
_FILL_REF = PatternFill(start_color="FCD5B4", end_color="FCD5B4", fill_type="solid")         # orange
_FILL_NEW = PatternFill(start_color="FF9999", end_color="FF9999", fill_type="solid")         # red
_FONT_NEW = Font(color="FF0000", bold=True)
_FONT_REF = Font(color="E26B0A", bold=False)

_LEVEL_FILL = {
    MatchLevel.EXACT: _FILL_EXACT,
    MatchLevel.FUZZY_ID: _FILL_FUZZY,
    MatchLevel.SEMANTIC_HIGH: _FILL_FUZZY,
    MatchLevel.SEMANTIC_MID: _FILL_SEMANTIC,
    MatchLevel.SEMANTIC_REF: _FILL_REF,
    MatchLevel.LLM_INFERRED: _FILL_SEMANTIC,
    MatchLevel.NEW_CASE: _FILL_NEW,
}


class ExcelWriter:
    """Write match results back into an Excel RFP file."""

    def __init__(
        self,
        source_path: Path,
        output_path: Path,
        template: TemplateConfig,
        header_row: int,
        column_map: dict[str, Optional[int]],
    ):
        self.source_path = Path(source_path)
        self.output_path = Path(output_path)
        self.template = template
        self.header_row = header_row
        self.column_map = column_map

    def write(self, results: list[MatchResult]) -> Path:
        """Write results to the output Excel file."""
        shutil.copy2(self.source_path, self.output_path)
        wb = load_workbook(self.output_path)

        if self.template.sheet_name:
            ws = wb[self.template.sheet_name]
        else:
            ws = wb.active

        status_col = self.column_map.get("response_status")
        detail_col = self.column_map.get("response_detail")
        aux_col = self._find_or_create_aux_columns(ws)

        for result in results:
            row = result.source_case.row_index
            if row is None:
                continue

            is_new = result.match_level == MatchLevel.NEW_CASE

            if result.matched_case and status_col:
                cell = ws.cell(row=row, column=status_col)
                cell.value = result.matched_case.response_status

            if result.matched_case and detail_col:
                cell = ws.cell(row=row, column=detail_col)
                cell.value = result.matched_case.response_detail

            fill = _LEVEL_FILL.get(result.match_level, _FILL_NEW)
            if status_col:
                ws.cell(row=row, column=status_col).fill = fill
            if detail_col:
                ws.cell(row=row, column=detail_col).fill = fill

            if is_new:
                max_col = ws.max_column
                for col in range(1, max_col + 1):
                    cell = ws.cell(row=row, column=col)
                    cell.font = _FONT_NEW
                    cell.fill = _FILL_NEW

            if aux_col:
                ws.cell(row=row, column=aux_col["confidence"]).value = (
                    confidence_label(result.confidence)
                )
                ws.cell(row=row, column=aux_col["match_type"]).value = (
                    result.match_level.value
                )
                ws.cell(row=row, column=aux_col["source"]).value = (
                    result.matched_case.source_file if result.matched_case else ""
                )
                ws.cell(row=row, column=aux_col["notes"]).value = result.notes

        wb.save(self.output_path)
        wb.close()
        return self.output_path

    def write_diff(self, results: list[MatchResult], diff_path: Path) -> Optional[Path]:
        """Write diff cases to a separate Excel with two sheets:
        - 'Referenced' (orange): cases matched via deep KB search, with reference answer
        - 'New Cases' (red): truly new cases with no match at all
        """
        ref_results = [
            r for r in results
            if r.match_level in (
                MatchLevel.SEMANTIC_REF, MatchLevel.SEMANTIC_MID,
                MatchLevel.FUZZY_ID, MatchLevel.SEMANTIC_HIGH,
            )
        ]
        new_results = [
            r for r in results
            if r.match_level == MatchLevel.NEW_CASE
        ]
        if not ref_results and not new_results:
            return None

        wb = Workbook()

        # --- Sheet 1: Referenced from KB (orange) ---
        ws_ref = wb.active
        ws_ref.title = "Referenced from KB"
        self._write_diff_sheet(ws_ref, ref_results, is_new_sheet=False)

        # --- Sheet 2: Truly New Cases (red) ---
        ws_new = wb.create_sheet("New Cases")
        self._write_diff_sheet(ws_new, new_results, is_new_sheet=True)

        wb.save(diff_path)
        wb.close()
        return diff_path

    def _write_diff_sheet(self, ws, diff_results: list[MatchResult], is_new_sheet: bool):
        """Write one diff sheet."""
        headers = [
            "Case ID", "Description", "Category",
            "Match Type", "Confidence", "Similarity",
            "Ref Case ID", "Ref Source",
            "Ref Status", "Ref Detail",
            "Notes",
        ]
        if is_new_sheet:
            headers = [
                "Case ID", "Description", "Category",
                "Notes",
            ]

        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(
            start_color="C0504D" if is_new_sheet else "E26B0A",
            end_color="C0504D" if is_new_sheet else "E26B0A",
            fill_type="solid",
        )
        for col_idx, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill

        for row_idx, result in enumerate(diff_results, 2):
            src = result.source_case
            matched = result.matched_case

            if is_new_sheet:
                ws.cell(row=row_idx, column=1, value=src.case_id)
                ws.cell(row=row_idx, column=2, value=src.requirement_text)
                ws.cell(row=row_idx, column=3, value=src.category)
                ws.cell(row=row_idx, column=4, value=result.notes)
                for col in range(1, len(headers) + 1):
                    ws.cell(row=row_idx, column=col).font = _FONT_NEW
                    ws.cell(row=row_idx, column=col).fill = _FILL_NEW
            else:
                ws.cell(row=row_idx, column=1, value=src.case_id)
                ws.cell(row=row_idx, column=2, value=src.requirement_text)
                ws.cell(row=row_idx, column=3, value=src.category)
                ws.cell(row=row_idx, column=4, value=result.match_level.value)
                ws.cell(row=row_idx, column=5, value=confidence_label(result.confidence))
                ws.cell(row=row_idx, column=6, value=f"{result.similarity_score:.3f}" if result.similarity_score else "")
                ws.cell(row=row_idx, column=7, value=matched.case_id if matched else "")
                ws.cell(row=row_idx, column=8, value=matched.source_file if matched else "")
                ws.cell(row=row_idx, column=9, value=matched.response_status if matched else "")
                ws.cell(row=row_idx, column=10, value=matched.response_detail if matched else "")
                ws.cell(row=row_idx, column=11, value=result.notes)
                for col in range(1, len(headers) + 1):
                    ws.cell(row=row_idx, column=col).font = _FONT_REF
                    ws.cell(row=row_idx, column=col).fill = _FILL_REF

        for col_idx in range(1, len(headers) + 1):
            letter = ws.cell(row=1, column=col_idx).column_letter
            ws.column_dimensions[letter].width = 20
        # wider columns for text
        ws.column_dimensions["B"].width = 55
        if not is_new_sheet:
            ws.column_dimensions["J"].width = 55

    def _find_or_create_aux_columns(self, ws) -> dict[str, int]:
        """Add auxiliary columns for match metadata."""
        max_col = ws.max_column + 1

        aux_headers = {
            "confidence": "[Agent] Confidence",
            "match_type": "[Agent] Match Type",
            "source": "[Agent] Source",
            "notes": "[Agent] Notes",
        }

        result = {}
        header_font = Font(bold=True, color="4472C4")

        for key, header in aux_headers.items():
            col = max_col
            max_col += 1
            ws.cell(row=self.header_row, column=col).value = header
            ws.cell(row=self.header_row, column=col).font = header_font
            result[key] = col

        return result
