"""Import historical RFP documents into the knowledge base."""

from pathlib import Path
from typing import Optional

from rfp_agent.models import CaseRecord
from rfp_agent.parser.excel_parser import ExcelParser, SoftBankParser
from rfp_agent.parser.template_loader import TemplateConfig, load_template
from rfp_agent.parser.normalizer import normalize_case_id, extract_base_id
from rfp_agent.kb.store import KnowledgeStore


class Importer:
    """Import RFP files into the knowledge base."""

    def __init__(self, store: KnowledgeStore, vector_store=None):
        self.store = store
        self.vector_store = vector_store

    def import_excel(
        self,
        file_path: Path,
        template: TemplateConfig,
        replace: bool = False,
    ) -> dict:
        """Import an Excel RFP file.

        Returns a summary dict with counts.
        """
        file_path = Path(file_path)
        source_name = file_path.name

        if self.store.has_source(source_name):
            if replace:
                deleted = self.store.delete_by_source(source_name)
            else:
                return {
                    "status": "skipped",
                    "file": source_name,
                    "reason": "already imported (use --replace to re-import)",
                }

        if template.columns.case_id == "__row_based__":
            parser = SoftBankParser(file_path, template)
        else:
            parser = ExcelParser(file_path, template)
        parser.open()
        records = parser.parse()
        parser.close()

        has_response = [
            r for r in records
            if r.response_status or r.response_detail
        ]

        if not has_response:
            return {
                "status": "warning",
                "file": source_name,
                "total_cases": len(records),
                "with_response": 0,
                "reason": "no cases with responses found",
            }

        bulk = [
            (r, normalize_case_id(r.case_id), extract_base_id(r.case_id))
            for r in has_response
        ]
        inserted = self.store.insert_cases(bulk)

        if self.vector_store:
            ids = [normalize_case_id(r.case_id) for r in has_response]
            texts = [
                f"{r.case_id} {r.requirement_text}" for r in has_response
            ]
            metadatas = [
                {"operator": r.operator, "region": r.region, "source": r.source_file}
                for r in has_response
            ]
            self.vector_store.add_batch(ids, texts, metadatas)

        return {
            "status": "success",
            "file": source_name,
            "total_cases": len(records),
            "imported": inserted,
            "skipped_no_response": len(records) - len(has_response),
        }

    def import_directory(
        self,
        dir_path: Path,
        template_name: Optional[str] = None,
        recursive: bool = False,
        replace: bool = False,
    ) -> list[dict]:
        """Import all Excel files from a directory."""
        dir_path = Path(dir_path)
        pattern = "**/*.xlsx" if recursive else "*.xlsx"
        results = []

        for xlsx_file in sorted(dir_path.glob(pattern)):
            if xlsx_file.name.startswith("~$"):
                continue

            tpl_name = template_name
            if not tpl_name:
                tpl_name = self._guess_template(xlsx_file)
            if not tpl_name:
                results.append({
                    "status": "skipped",
                    "file": xlsx_file.name,
                    "reason": "no template specified or auto-detected",
                })
                continue

            template = load_template(tpl_name)
            result = self.import_excel(xlsx_file, template, replace=replace)
            results.append(result)

        return results

    def _guess_template(self, file_path: Path) -> Optional[str]:
        """Try to guess the template from the filename."""
        name_lower = file_path.stem.lower()
        mapping = {
            "verizon": "verizon",
            "vzw": "verizon",
            "tmo": "tmo",
            "tmobile": "tmo",
            "t-mobile": "tmo",
            "att": "att",
            "at&t": "att",
            "gcf": "gcf",
            "ptcrb": "ptcrb",
            "softbank": "softbank",
            "ee": "ee",
        }
        for keyword, template_name in mapping.items():
            if keyword in name_lower:
                return template_name
        return None
