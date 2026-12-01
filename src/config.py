import os
from pathlib import Path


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