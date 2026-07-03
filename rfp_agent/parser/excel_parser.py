"""Parse Excel RFP documents using template configurations."""

from pathlib import Path
from typing import Optional

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from rfp_agent.models import CaseRecord
from rfp_agent.parser.template_loader import TemplateConfig


def _normalize_header(value: str) -> str:
    """Normalize header text for comparison: lowercase, collapse whitespace."""
    import re
    return re.sub(r"\s+", " ", value.strip().lower())


def _find_column_index(ws: Worksheet, header_row: int, column_name: str) -> Optional[int]:
    """Find the column index (1-based) matching the given header name."""
    if not column_name:
        return None
    target = _normalize_header(column_name)
    for cell in ws[header_row]:
        if cell.value:
            cell_text = _normalize_header(str(cell.value))
            if cell_text == target or target in cell_text:
                return cell.column
    return None


def _auto_detect_header_row(ws: Worksheet, template: TemplateConfig, max_scan: int = 20) -> int:
    """Try to auto-detect the header row if the configured one doesn't match."""
    target_col = _normalize_header(template.columns.case_id)
    for row_num in range(1, min(max_scan + 1, ws.max_row + 1)):
        for cell in ws[row_num]:
            if cell.value and target_col in _normalize_header(str(cell.value)):
                return row_num
    return template.header_row


class ExcelParser:
    """Parse an Excel RFP file using a template configuration."""

    def __init__(self, file_path: Path, template: TemplateConfig):
        self.file_path = Path(file_path)
        self.template = template
        self._wb = None
        self._ws = None
        self._col_map: dict[str, Optional[int]] = {}
        self._header_row: int = template.header_row

    def open(self):
        self._wb = load_workbook(self.file_path, data_only=True)
        if self.template.sheet_name:
            self._ws = self._wb[self.template.sheet_name]
        else:
            self._ws = self._wb.active

        self._header_row = _auto_detect_header_row(self._ws, self.template)
        self._build_column_map()

    def _open_sheet(self, sheet_name: str):
        """Switch to a specific sheet and rebuild column map."""
        self._ws = self._wb[sheet_name]
        self._header_row = _auto_detect_header_row(self._ws, self.template)
        self._build_column_map()

    def _build_column_map(self):
        cols = self.template.columns
        self._col_map = {
            "case_id": _find_column_index(self._ws, self._header_row, cols.case_id),
            "requirement": _find_column_index(self._ws, self._header_row, cols.requirement),
            "response_status": _find_column_index(self._ws, self._header_row, cols.response_status),
            "response_detail": _find_column_index(self._ws, self._header_row, cols.response_detail),
            "category": _find_column_index(self._ws, self._header_row, cols.category),
            "spec_reference": _find_column_index(self._ws, self._header_row, cols.spec_reference),
        }

        missing = []
        if not self._col_map["case_id"]:
            missing.append(f"case_id ('{cols.case_id}')")
        if not self._col_map["requirement"]:
            missing.append(f"requirement ('{cols.requirement}')")
        if missing:
            raise ValueError(
                f"Required columns not found in '{self.file_path.name}': {', '.join(missing)}. "
                f"Check template column names match the actual Excel headers."
            )

    def _cell_value(self, row: int, col_key: str) -> str:
        col_idx = self._col_map.get(col_key)
        if col_idx is None:
            return ""
        val = self._ws.cell(row=row, column=col_idx).value
        return str(val).strip() if val is not None else ""

    def _parse_current_sheet(self, sheet_label: str = "") -> list[CaseRecord]:
        """Parse case records from the currently active sheet."""
        records = []
        for row in range(self._header_row + 1, self._ws.max_row + 1):
            case_id = self._cell_value(row, "case_id")
            if not case_id:
                continue

            category = self._cell_value(row, "category")
            if sheet_label and not category:
                category = sheet_label

            record = CaseRecord(
                case_id=case_id,
                requirement_text=self._cell_value(row, "requirement"),
                operator=self.template.operator,
                region=self.template.region,
                category=category,
                response_status=self._cell_value(row, "response_status"),
                response_detail=self._cell_value(row, "response_detail"),
                spec_reference=self._cell_value(row, "spec_reference"),
                source_file=self.file_path.name,
                row_index=row,
                extra={"sheet": sheet_label} if sheet_label else {},
            )
            records.append(record)
        return records

    def parse(self) -> list[CaseRecord]:
        """Parse all case records from the Excel file."""
        if self._wb is None:
            self._wb = load_workbook(self.file_path, data_only=True)

        if self.template.sheets:
            all_records = []
            for sheet_name in self.template.sheets:
                if sheet_name not in self._wb.sheetnames:
                    continue
                self._open_sheet(sheet_name)
                all_records.extend(self._parse_current_sheet(sheet_label=sheet_name))
            return all_records

        if self._ws is None:
            self.open()
        return self._parse_current_sheet()

    @property
    def workbook(self):
        return self._wb

    @property
    def worksheet(self):
        return self._ws

    @property
    def column_map(self) -> dict[str, Optional[int]]:
        return dict(self._col_map)

    @property
    def header_row(self) -> int:
        return self._header_row

    def close(self):
        if self._wb:
            self._wb.close()
            self._wb = None
            self._ws = None


class SoftBankParser:
    """Parse SoftBank-style RFP with hierarchical structure and no standard Case ID.

    SoftBank format uses:
      Col B = Section (e.g. "1. 本体")
      Col C = Subsection (e.g. "1.1. サイズ・形状・重量")
      Col D = Item number (optional, e.g. "1. 本体形状")
      Col E = Requirement detail
      Col F = Priority (A=Must, B=Should, C=Option)
      Col G = Response (A=OK, B=Conditional, C=Not supported)
      Col H = Notes / comments
    """

    def __init__(self, file_path: Path, template: TemplateConfig):
        self.file_path = Path(file_path)
        self.template = template
        self._wb = None

    def open(self):
        self._wb = load_workbook(self.file_path, data_only=True)

    def parse(self) -> list[CaseRecord]:
        if self._wb is None:
            self.open()

        sheet_name = self.template.sheet_name or self._wb.sheetnames[0]
        ws = self._wb[sheet_name]

        import re
        records = []
        section = ""
        subsection = ""

        for row_idx in range(3, ws.max_row + 1):
            b = ws.cell(row=row_idx, column=2).value
            c = ws.cell(row=row_idx, column=3).value
            d = ws.cell(row=row_idx, column=4).value
            e = ws.cell(row=row_idx, column=5).value  # requirement
            g = ws.cell(row=row_idx, column=7).value  # response
            h = ws.cell(row=row_idx, column=8).value  # notes

            if b and str(b).strip():
                section = str(b).strip()
            if c and str(c).strip():
                subsection = str(c).strip()

            req_text = str(e).strip() if e else ""
            if not req_text:
                continue

            # Build synthetic case ID
            item_str = str(d).strip() if d and str(d).strip() else ""
            parts = []
            m = re.match(r"(\d+)", section)
            if m:
                parts.append(m.group(1))
            m = re.match(r"([\d.]+)", subsection)
            if m:
                parts.append(m.group(1).rstrip("."))
            if item_str:
                m = re.match(r"(\d+)", item_str)
                if m:
                    parts.append(m.group(1))

            if parts:
                case_id = f"SB-{'.'.join(parts)}-R{row_idx}"
            else:
                case_id = f"SB-R{row_idx}"

            # Build category from section + subsection
            category = section
            if subsection and subsection != section:
                category = f"{section} > {subsection}"

            # Spec reference from item column
            spec_ref = item_str

            resp_status = str(g).strip() if g else ""
            resp_detail = str(h).strip() if h else ""

            records.append(CaseRecord(
                case_id=case_id,
                requirement_text=req_text,
                operator=self.template.operator,
                region=self.template.region,
                category=category,
                response_status=resp_status,
                response_detail=resp_detail,
                spec_reference=spec_ref,
                source_file=self.file_path.name,
                row_index=row_idx,
            ))

        return records

    @property
    def workbook(self):
        return self._wb

    def close(self):
        if self._wb:
            self._wb.close()
            self._wb = None
