import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / '.env')


@dataclass
class Settings:
    database: Path = field(default_factory=lambda: ROOT / os.getenv('FLOATCHAT_DB', 'data/argo.sqlite3'))
    api_key: str = field(default_factory=lambda: os.getenv('GROQ_API_KEY', ''))
    model: str = field(default_factory=lambda: os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b'))
    max_upload_bytes: int = field(default_factory=lambda: int(os.getenv('FLOATCHAT_MAX_UPLOAD_MB', '50')) * 1024 * 1024)
    max_rows: int = field(default_factory=lambda: int(os.getenv('FLOATCHAT_MAX_ROWS', '500000')))
    max_anomaly_records: int = field(default_factory=lambda: int(os.getenv('FLOATCHAT_MAX_ANOMALY_ROWS', '1000000')))
    session_seconds: int = field(default_factory=lambda: int(os.getenv('FLOATCHAT_SESSION_MINUTES', '30')) * 60)
    max_sessions: int = field(default_factory=lambda: int(os.getenv('FLOATCHAT_MAX_SESSIONS', '8')))
    log_dir: Path = field(default_factory=lambda: ROOT / os.getenv('FLOATCHAT_LOG_DIR', 'logs'))
    mlflow_tracking_uri: str = field(default_factory=lambda: os.getenv('MLFLOW_TRACKING_URI', (ROOT / 'mlruns').resolve().as_uri()))
    mlflow_live: bool = field(default_factory=lambda: os.getenv('FLOATCHAT_MLFLOW_LIVE', '0') == '1')
    query_seconds: float = 5.0
    result_limit: int = 500
