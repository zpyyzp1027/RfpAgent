"""SQLite-based knowledge base for structured case storage."""

import sqlite3
from pathlib import Path
from typing import Optional

from rfp_agent.models import CaseRecord
from rfp_agent.config import DB_PATH


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    case_id_normalized TEXT NOT NULL,
    case_id_base TEXT NOT NULL,
    operator TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    requirement_text TEXT NOT NULL DEFAULT '',
    response_status TEXT NOT NULL DEFAULT '',
    response_detail TEXT NOT NULL DEFAULT '',
    spec_reference TEXT NOT NULL DEFAULT '',
    source_file TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_case_id_normalized ON cases(case_id_normalized);
CREATE INDEX IF NOT EXISTS idx_case_id_base ON cases(case_id_base);
CREATE INDEX IF NOT EXISTS idx_operator ON cases(operator);
CREATE INDEX IF NOT EXISTS idx_region ON cases(region);
"""


class KnowledgeStore:
    """SQLite storage for historical RFP case responses."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DB_PATH
        self._conn: Optional[sqlite3.Connection] = None

    def open(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *args):
        self.close()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.open()
        return self._conn

    def insert_case(self, record: CaseRecord, normalized_id: str, base_id: str) -> int:
        cursor = self.conn.execute(
            """INSERT INTO cases
               (case_id, case_id_normalized, case_id_base,
                operator, region, category,
                requirement_text, response_status, response_detail,
                spec_reference, source_file)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.case_id, normalized_id, base_id,
                record.operator, record.region, record.category,
                record.requirement_text, record.response_status,
                record.response_detail, record.spec_reference,
                record.source_file,
            ),
        )
        self.conn.commit()
        return cursor.lastrowid

    def insert_cases(self, records: list[tuple[CaseRecord, str, str]]) -> int:
        """Bulk insert cases. Each tuple is (record, normalized_id, base_id)."""
        rows = [
            (
                r.case_id, nid, bid,
                r.operator, r.region, r.category,
                r.requirement_text, r.response_status,
                r.response_detail, r.spec_reference, r.source_file,
            )
            for r, nid, bid in records
        ]
        self.conn.executemany(
            """INSERT INTO cases
               (case_id, case_id_normalized, case_id_base,
                operator, region, category,
                requirement_text, response_status, response_detail,
                spec_reference, source_file)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def find_exact(self, normalized_id: str) -> list[CaseRecord]:
        """Find cases by exact normalized case ID."""
        rows = self.conn.execute(
            "SELECT * FROM cases WHERE case_id_normalized = ? ORDER BY updated_at DESC",
            (normalized_id,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def find_by_base_id(self, base_id: str) -> list[CaseRecord]:
        """Find cases by base ID (ignoring version suffixes)."""
        rows = self.conn.execute(
            "SELECT * FROM cases WHERE case_id_base = ? ORDER BY updated_at DESC",
            (base_id,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def find_by_operator(self, operator: str) -> list[CaseRecord]:
        rows = self.conn.execute(
            "SELECT * FROM cases WHERE operator = ? ORDER BY case_id_normalized",
            (operator,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()
        return row[0]

    def stats(self) -> dict:
        """Get knowledge base statistics."""
        total = self.count()
        operators = self.conn.execute(
            "SELECT operator, COUNT(*) as cnt FROM cases GROUP BY operator ORDER BY cnt DESC"
        ).fetchall()
        regions = self.conn.execute(
            "SELECT region, COUNT(*) as cnt FROM cases GROUP BY region ORDER BY cnt DESC"
        ).fetchall()
        sources = self.conn.execute(
            "SELECT source_file, COUNT(*) as cnt FROM cases GROUP BY source_file ORDER BY cnt DESC"
        ).fetchall()
        return {
            "total_cases": total,
            "by_operator": {r["operator"]: r["cnt"] for r in operators},
            "by_region": {r["region"]: r["cnt"] for r in regions},
            "by_source": {r["source_file"]: r["cnt"] for r in sources},
        }

    def _row_to_record(self, row: sqlite3.Row) -> CaseRecord:
        return CaseRecord(
            case_id=row["case_id"],
            requirement_text=row["requirement_text"],
            operator=row["operator"],
            region=row["region"],
            category=row["category"],
            response_status=row["response_status"],
            response_detail=row["response_detail"],
            spec_reference=row["spec_reference"],
            source_file=row["source_file"],
        )

    def has_source(self, source_file: str) -> bool:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM cases WHERE source_file = ?",
            (source_file,),
        ).fetchone()
        return row[0] > 0

    def delete_by_source(self, source_file: str) -> int:
        cursor = self.conn.execute(
            "DELETE FROM cases WHERE source_file = ?",
            (source_file,),
        )
        self.conn.commit()
        return cursor.rowcount
