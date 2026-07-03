"""Background task manager for RFP answer jobs."""

import uuid
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class TaskStatus(Enum):
    PENDING = "pending"
    PARSING = "parsing"
    MATCHING = "matching"
    DEEP_SEARCH = "deep_search"
    LLM_INFERENCE = "llm_inference"
    WRITING = "writing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class LogEntry:
    """Single log line attached to a task."""
    timestamp: float
    level: str       # INFO / WARN / ERROR / DEBUG
    message: str

    def to_dict(self) -> dict:
        return {
            "ts": self.timestamp,
            "level": self.level,
            "msg": self.message,
        }


@dataclass
class AnswerTask:
    """Tracks a single RFP answer job."""
    task_id: str
    input_file: str
    template: str
    model_key: str
    use_llm: bool
    status: TaskStatus = TaskStatus.PENDING
    progress_msg: str = ""
    total_cases: int = 0
    matched: int = 0
    ref_from_kb: int = 0
    new_cases: int = 0
    llm_inferred: int = 0
    output_answered: Optional[str] = None
    output_diff: Optional[str] = None
    output_report: Optional[str] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    logs: list[LogEntry] = field(default_factory=list)

    # --- Logging helpers ---------------------------------------------------

    def log(self, message: str, level: str = "INFO"):
        """Append a timestamped log entry."""
        self.logs.append(LogEntry(
            timestamp=time.time(),
            level=level,
            message=message,
        ))

    def log_info(self, message: str):
        self.log(message, "INFO")

    def log_warn(self, message: str):
        self.log(message, "WARN")

    def log_error(self, message: str):
        self.log(message, "ERROR")

    def log_debug(self, message: str):
        self.log(message, "DEBUG")

    # --- Serialisation -----------------------------------------------------

    def to_dict(self, log_offset: int = 0) -> dict:
        """Serialise task state.

        *log_offset*: only include log entries starting from this index,
        so the frontend can request incremental updates.
        """
        return {
            "task_id": self.task_id,
            "input_file": self.input_file,
            "template": self.template,
            "model_key": self.model_key,
            "use_llm": self.use_llm,
            "status": self.status.value,
            "progress_msg": self.progress_msg,
            "total_cases": self.total_cases,
            "matched": self.matched,
            "ref_from_kb": self.ref_from_kb,
            "new_cases": self.new_cases,
            "llm_inferred": self.llm_inferred,
            "output_answered": self.output_answered,
            "output_diff": self.output_diff,
            "output_report": self.output_report,
            "error": self.error,
            "logs": [e.to_dict() for e in self.logs[log_offset:]],
            "log_total": len(self.logs),
        }


class TaskManager:
    """In-memory task store."""

    def __init__(self):
        self._tasks: dict[str, AnswerTask] = {}

    def create(self, input_file: str, template: str, model_key: str, use_llm: bool) -> AnswerTask:
        task_id = uuid.uuid4().hex[:12]
        task = AnswerTask(
            task_id=task_id,
            input_file=input_file,
            template=template,
            model_key=model_key,
            use_llm=use_llm,
        )
        self._tasks[task_id] = task
        return task

    def get(self, task_id: str) -> Optional[AnswerTask]:
        return self._tasks.get(task_id)

    def list_all(self) -> list[AnswerTask]:
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)
