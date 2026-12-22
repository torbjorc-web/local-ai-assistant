import ast
import re
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "requirements-linux-runner.lock"
RUNTIME_MODULES = (
    "src/jobagent_linux_runner.py",
    "src/job_agent_startup_runner.py",
    "src/job_agent.py",
    "src/job_report_delivery.py",
    "src/jobagent_execution_lock.py",
    "src/config.py",
    "src/arbeidsplassen_feed.py",
    "src/web_search.py",
    "src/web_result_ranker.py",
    "src/services/commute.py",
    "src/services/ego_browser.py",
    "src/services/job_readonly_reader.py",
    "src/services/job_network.py",
    "src/services/job_database.py",
    "src/services/job_filters.py",
    "src/services/jobagent_timing.py",
    "src/services/job_advertisement.py",
)

EXPECTED_DIRECT = {
    "httpx": "0.29.0",
    "ollama": "0.6.3",
}
EXPECTED_TRANSITIVE = {
    "annotated-types": "0.8.0",
    "anyio": "4.16.0",
    "certifi": "2026.11.20",
    "h11": "0.16.0",
    "httpcore": "1.0.9",
    "idna": "3.22",
    "pydantic": "2.14.4",
    "pydantic-core": "2.50.5",
    "typing-extensions": "4.16.0",
    "typing-inspection": "0.4.5",
}


def _lock_entries():
    entries = {}
    for line in LOCK_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        match = re.fullmatch(
            r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+_-]*)",
            line,
        )
        assert match, f"Lock entry is not an exact version pin: {line}"
        name, version = match.groups()
        normalized_name = name.lower().replace("_", "-")
        assert normalized_name not in entries, f"Duplicate package: {name}"
        entries[normalized_name] = version
    return entries


def test_linux_runner_lock_has_only_exact_approved_runtime_pins():
    expected = EXPECTED_DIRECT | EXPECTED_TRANSITIVE

    assert _lock_entries() == expected


def test_linux_runner_direct_roots_match_imports_and_project_requirements():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    job_agent = (ROOT / "src" / "job_agent.py").read_text(encoding="utf-8")
    ego_browser = (
        ROOT / "src" / "services" / "ego_browser.py"
    ).read_text(encoding="utf-8")
    web_search = (ROOT / "src" / "web_search.py").read_text(encoding="utf-8")

    assert "httpx==0.29.0" in requirements.splitlines()
    assert "ollama==0.6.3" in requirements.splitlines()
    assert re.search(r"(?m)^import httpx$", job_agent)
    assert re.search(r"(?m)^import httpx$", ego_browser)
    assert re.search(r"(?m)^from ollama import ", job_agent)
    assert re.search(r"(?m)^import ollama$", web_search)
    assert set(_lock_entries()) == EXPECTED_DIRECT.keys() | EXPECTED_TRANSITIVE.keys()


def test_linux_runner_import_graph_has_no_unlocked_external_roots():
    imported_roots = set()
    ignored_roots = sys.stdlib_module_names | {"src", "__future__"}

    for relative_path in RUNTIME_MODULES:
        source = (ROOT / relative_path).read_text(encoding="utf-8-sig")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported_roots.update(
                    alias.name.split(".", 1)[0]
                    for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".", 1)[0])

    assert imported_roots - ignored_roots == set(EXPECTED_DIRECT)


def test_linux_runner_lock_documents_target_and_transitive_metadata():
    lock_text = LOCK_PATH.read_text(encoding="utf-8")

    for metadata in (
        "# Target: CPython 3.12; Linux x86_64.",
        "# Direct runtime roots from the Linux JobAgent import path: httpx, ollama.",
        "# Requires-Dist edges verified from installed distribution metadata:",
        "# httpx -> anyio, certifi, httpcore, idna",
        "# ollama -> httpx, pydantic",
        "# httpcore -> certifi, h11",
        "# pydantic -> annotated-types, pydantic-core, typing-extensions, typing-inspection",
        "# pydantic-core -> typing-extensions",
        "# typing-inspection -> typing-extensions",
        "# anyio -> idna, typing-extensions",
    ):
        assert metadata in lock_text
