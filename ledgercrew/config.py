import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def database_url() -> str:
    return os.getenv("DATABASE_URL", "sqlite:///data/company.db")


def checkpoint_db() -> str:
    path = os.getenv("CHECKPOINT_DB", "data/cases.db")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return path


def auto_approve_limit() -> int:
    """In paise."""
    return int(os.getenv("AUTO_APPROVE_LIMIT", "100000")) * 100


def gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
