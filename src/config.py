import logging
import os
from pathlib import Path


def job_agent_enabled() -> bool:
    value = os.environ.get("JOB_AGENT_ENABLED", "").strip().lower()
    if value not in {"", "true", "false"}:
        logging.getLogger(__name__).warning(
            "Invalid JOB_AGENT_ENABLED; JobAgent remains disabled"
        )
    return value == "true"


def gateway_broker_enabled() -> bool:
    value = os.environ.get("LOCAL_AI_GATEWAY_BROKER_ENABLED", "").strip().lower()
    if value not in {"", "true", "false"}:
        logging.getLogger(__name__).warning(
            "Invalid LOCAL_AI_GATEWAY_BROKER_ENABLED; Gateway Broker remains disabled"
        )
    return value == "true"


def require_job_agent_enabled() -> None:
    if not job_agent_enabled():
        raise RuntimeError("JOB_AGENT_ENABLED must be explicitly true")


def job_agent_runner_enabled() -> bool:
    value = os.environ.get("JOB_AGENT_RUNNER_ENABLED", "").strip().lower()
    if value not in {"", "true", "false"}:
        logging.getLogger(__name__).warning(
            "Invalid JOB_AGENT_RUNNER_ENABLED; JobAgent runner remains disabled"
        )
    return value == "true"


def require_job_agent_runner_enabled() -> None:
    require_job_agent_enabled()
    if not job_agent_runner_enabled():
        raise RuntimeError("JOB_AGENT_RUNNER_ENABLED must be explicitly true")


def job_agent_configured() -> bool:
    if not job_agent_enabled():
        return False
    path = os.environ.get("JOB_AGENT_DB_PATH")
    if path is None:
        return False
    if not path.strip():
        raise ValueError("JOB_AGENT_DB_PATH must not be empty or whitespace")
    return True


TESSERACT_COMMAND = Path(
    os.environ.get(
        "TESSERACT_COMMAND",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    )
)
OCR_LANGUAGES = os.environ.get(
    "OCR_LANGUAGES",
    "nor+eng",
)

MODEL = os.environ.get(
    "MODEL",
    "gemma3:4b",
)

AGENT_MODEL = os.environ.get(
    "AGENT_MODEL",
    "qwen3:8b-q4_K_M",
)

EMBEDDING_MODEL = os.environ.get(
    "EMBEDDING_MODEL",
    "embeddinggemma",
)

PROJECT_ROOT = Path(
    os.environ.get(
        "PROJECT_ROOT",
        ".",
    )
)

MEMORY_TOP_K = 3
MEMORY_MIN_SIMILARITY = 0.30

SEMANTIC_WEIGHT = 0.70
KEYWORD_WEIGHT = 0.30

DOCUMENTS_PATH = Path("data/documents")
MAX_UPLOAD_SIZE = 25 * 1024 * 1024

DOCUMENT_TOP_K = 4
DOCUMENT_MIN_SIMILARITY = 0.35

DOCUMENT_CHUNK_SIZE = 700
DOCUMENT_CHUNK_OVERLAP = 100

SUPPORTED_DOCUMENT_EXTENSIONS = {
    ".txt",
    ".md",
    ".pdf",
}

SYSTEM_PROMPT = (
    "Du er en hjelpsom lokal AI-assistent. "
    "Svar på samme språk som brukeren skriver."
)