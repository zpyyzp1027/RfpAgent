"""Global configuration for RFP Agent."""

from pathlib import Path
from dataclasses import dataclass, field

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
KB_DIR = DATA_DIR / "kb"
TEMPLATES_DIR = Path(__file__).parent / "templates"

DB_PATH = KB_DIR / "rfp_knowledge.db"
CHROMA_DIR = KB_DIR / "chroma"


@dataclass
class MatchConfig:
    exact_match: bool = True
    fuzzy_id_match: bool = True
    semantic_match: bool = True
    llm_inference: bool = False
    semantic_threshold_high: float = 0.9
    semantic_threshold_low: float = 0.7
    max_semantic_results: int = 5


@dataclass
class AppConfig:
    db_path: Path = field(default_factory=lambda: DB_PATH)
    chroma_dir: Path = field(default_factory=lambda: CHROMA_DIR)
    templates_dir: Path = field(default_factory=lambda: TEMPLATES_DIR)
    match: MatchConfig = field(default_factory=MatchConfig)

    def ensure_dirs(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.chroma_dir.mkdir(parents=True, exist_ok=True)
