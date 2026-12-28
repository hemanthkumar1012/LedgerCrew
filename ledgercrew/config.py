import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def database_url() -> str:
    if personal() and "NEON_DATABASE_URL" in os.environ:
        url = os.environ["NEON_DATABASE_URL"].strip()
        if not url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise RuntimeError("NEON_DATABASE_URL must be a PostgreSQL connection string")
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return os.getenv("DATABASE_URL", "sqlite:///data/company.db")


def scripted() -> bool:
    """Use the scripted stand-in instead of Gemini."""
    return os.getenv("MODEL", "gemini") == "scripted"


def personal() -> bool:
    return os.getenv("PERSONAL_WORKSPACES") == "1"


def demo() -> bool:
    """Anyone may open the website and decide. Only for sample data."""
    return not personal() and os.getenv("DEMO") == "1"


def uploads() -> bool:
    """Turned off on the public demo, where every visitor sees every case."""
    return os.getenv("UPLOADS", "1") == "1"


def local_jobs() -> int:
    """Cases checked at the same time when there is no Redis. Each one starts 4 MCP servers."""
    return int(os.getenv("LOCAL_JOBS", "1"))


def reviewers() -> dict[str, str]:
    """REVIEWERS=asha:key1,ravi:key2 -> {key: name}"""
    pairs = (p.split(":", 1) for p in os.getenv("REVIEWERS", "").split(",") if ":" in p)
    return {key.strip(): name.strip() for name, key in pairs if key.strip()}


def redis_url() -> str | None:
    return os.getenv("REDIS_URL") or None


def lease_seconds() -> float:
    return float(os.getenv("LEASE_SECONDS", "45"))


def max_attempts() -> int:
    """After so many tries without success, a case waits for a person."""
    return int(os.getenv("MAX_ATTEMPTS", "4"))


def history_key() -> bytes:
    """With a secret key, even someone who can write to the database cannot forge the history."""
    return os.getenv("HISTORY_KEY", "").encode() or b"no secret set"


def max_cases_per_hour() -> int:
    return int(os.getenv("MAX_CASES_PER_HOUR", "60"))


def checkpoint_db() -> str:
    path = os.getenv("CHECKPOINT_DB", "data/cases.db")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return path


def auto_approve_limit() -> int:
    """In paise."""
    return int(os.getenv("AUTO_APPROVE_LIMIT", "100000")) * 100


def gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
