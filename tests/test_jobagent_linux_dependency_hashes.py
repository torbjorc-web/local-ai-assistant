import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION_LOCK = ROOT / "requirements-linux-runner.lock"
HASH_LOCK = ROOT / "requirements-linux-runner-hashed.lock"
PIN_PATTERN = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+_-]*)"
)
HASH_PATTERN = re.compile(r"--hash=sha256:([0-9a-f]{64})")
ARTIFACT_PATTERN = re.compile(
    r"# Artifact: ([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+_-]*)"
    r" \| filename=([^|]+) \| tags=([^|]+) \| sha256=([0-9a-f]{64})"
    r" \| source=https://pypi\.org/pypi/([^/]+)/([^/]+)/json$"
)
EXPECTED_WHEELS = {
    "annotated-types": (
        "annotated_types-0.8.0-py3-none-any.whl",
        "py3-none-any",
    ),
    "anyio": ("anyio-4.16.0-py3-none-any.whl", "py3-none-any"),
    "certifi": ("certifi-2026.11.20-py3-none-any.whl", "py3-none-any"),
    "h11": ("h11-0.16.0-py3-none-any.whl", "py3-none-any"),
    "httpcore": ("httpcore-1.0.9-py3-none-any.whl", "py3-none-any"),
    "httpx": ("httpx-0.29.0-py3-none-any.whl", "py3-none-any"),
    "idna": ("idna-3.22-py3-none-any.whl", "py3-none-any"),
    "ollama": ("ollama-0.6.3-py3-none-any.whl", "py3-none-any"),
    "pydantic": ("pydantic-2.14.4-py3-none-any.whl", "py3-none-any"),
    "pydantic-core": (
        "pydantic_core-2.50.5-cp312-cp312-manylinux2014_x86_64."
        "manylinux_2_17_x86_64.whl",
        "cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64",
    ),
    "typing-extensions": (
        "typing_extensions-4.16.0-py3-none-any.whl",
        "py3-none-any",
    ),
    "typing-inspection": (
        "typing_inspection-0.4.5-py3-none-any.whl",
        "py3-none-any",
    ),
}


def _version_pins(path):
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = PIN_PATTERN.fullmatch(line)
        assert match, f"Expected an exact version pin: {line}"
        name, version = match.groups()
        normalized_name = name.lower().replace("_", "-")
        assert normalized_name not in pins, f"Duplicate package: {name}"
        pins[normalized_name] = version
    return pins


def _hashed_requirements():
    lines = [
        line.strip()
        for line in HASH_LOCK.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert len(lines) % 2 == 0, "Each requirement must have one hash line"

    requirements = {}
    for requirement_line, hash_line in zip(lines[::2], lines[1::2]):
        requirement = PIN_PATTERN.fullmatch(requirement_line.removesuffix(" \\"))
        digest = HASH_PATTERN.fullmatch(hash_line)
        assert requirement, (
            f"Expected an exact, continued requirement: {requirement_line}"
        )
        assert digest, f"Expected a SHA-256 hash: {hash_line}"
        name, version = requirement.groups()
        normalized_name = name.lower().replace("_", "-")
        assert normalized_name not in requirements, f"Duplicate package: {name}"
        requirements[normalized_name] = (version, digest.group(1))
    return requirements


def _artifact_records():
    records = {}
    for line in HASH_LOCK.read_text(encoding="utf-8").splitlines():
        if not line.startswith("# Artifact: "):
            continue
        match = ARTIFACT_PATTERN.fullmatch(line)
        assert match, f"Invalid artifact record: {line}"
        name, version, filename, tags, digest, source_name, source_version = (
            match.groups()
        )
        normalized_name = name.lower().replace("_", "-")
        assert normalized_name == source_name.lower().replace("_", "-")
        assert version == source_version
        assert normalized_name not in records, f"Duplicate artifact: {name}"
        records[normalized_name] = (version, filename.strip(), tags.strip(), digest)
    return records


def test_hash_lock_matches_exactly_the_existing_runtime_versions():
    assert len(_version_pins(VERSION_LOCK)) == 12
    assert _hashed_requirements().keys() == _version_pins(VERSION_LOCK).keys()
    assert {
        name: version
        for name, (version, _) in _hashed_requirements().items()
    } == _version_pins(VERSION_LOCK)


def test_every_requirement_has_a_sha256_hash_and_no_extra_options():
    requirements = _hashed_requirements()
    assert len(requirements) == 12
    assert all(
        re.fullmatch(r"[0-9a-f]{64}", digest)
        for _, digest in requirements.values()
    )


def test_artifacts_are_documented_as_exact_compatible_wheels_from_pypi():
    lock_text = HASH_LOCK.read_text(encoding="utf-8")
    assert "# Target: CPython 3.12; Linux x86_64; Ubuntu 24.04." in lock_text
    assert "# Package index: https://pypi.org/simple/" in lock_text
    assert "# Artifact host: https://files.pythonhosted.org/" in lock_text

    artifacts = _artifact_records()
    requirements = _hashed_requirements()
    assert artifacts.keys() == EXPECTED_WHEELS.keys()
    for name, (filename, tags) in EXPECTED_WHEELS.items():
        version, wheel_filename, wheel_tags, digest = artifacts[name]
        assert wheel_filename == filename
        assert wheel_tags == tags
        assert wheel_filename.endswith(".whl")
        assert version == requirements[name][0]
        assert digest == requirements[name][1]


def test_hash_lock_contains_only_pypi_wheel_requirements():
    lock_text = HASH_LOCK.read_text(encoding="utf-8")
    hosts = set(re.findall(r"https://([^/\s]+)", lock_text))
    assert hosts == {"pypi.org", "files.pythonhosted.org"}

    requirements = [
        line.strip()
        for line in lock_text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert all("://" not in line and " @ " not in line for line in requirements)
    assert all(
        line.endswith("\\") or line.startswith("--hash=sha256:")
        for line in requirements
    )
    assert not any(
        filename.endswith((".tar.gz", ".zip"))
        for _, filename, _, _ in _artifact_records().values()
    )
