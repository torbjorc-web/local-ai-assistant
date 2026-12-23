from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "Dockerfile"


def test_dockerfile_uses_a_dedicated_non_root_runtime_user():
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert "USER 10001:10001" in dockerfile.splitlines()


def test_dockerfile_limits_writes_and_removes_group_write():
    lines = DOCKERFILE.read_text(encoding="utf-8").splitlines()
    copied_files = [
        index for index, line in enumerate(lines) if line.startswith("COPY ")
    ]
    hardening_line = next(
        index for index, line in enumerate(lines)
        if "chmod -R go-w /app" in line
    )
    dockerfile = "\n".join(lines)

    assert hardening_line > max(copied_files)
    assert "mkdir -p /app/data/documents" in dockerfile
    assert "chown -R 10001:10001 /app/data" in dockerfile
    assert dockerfile.index("USER 10001:10001") > hardening_line


def test_dockerfile_grants_runtime_read_access_without_group_or_world_write():
    lines = DOCKERFILE.read_text(encoding="utf-8").splitlines()
    copied_files = [
        index for index, line in enumerate(lines) if line.startswith("COPY ")
    ]
    read_permission_line = next(
        (
            index for index, line in enumerate(lines)
            if "chmod -R a+rX /app" in line
        ),
        None,
    )
    write_hardening_line = next(
        index for index, line in enumerate(lines)
        if "chmod -R go-w /app" in line
    )

    assert read_permission_line is not None
    assert max(copied_files) < read_permission_line < write_hardening_line
