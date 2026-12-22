import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_compose_uses_file_secrets_and_explicit_access_group(tmp_path):
    username = tmp_path / "username"
    password_hash = tmp_path / "password-hash"
    username.write_text("synthetic-username-value", encoding="utf-8")
    password_hash.write_text("synthetic-hash-value", encoding="utf-8")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "MULTICOM_OLLAMA_HOST": "http://192.0.2.10:11434",
        "MULTICOM_AUTH_USERNAME_SECRET_FILE": str(username),
        "MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE": str(password_hash),
        "MULTICOM_AUTH_SECRETS_GID": "32123",
    }
    result = subprocess.run(
        ["docker", "compose", "--env-file", os.devnull, "-f",
         str(ROOT / "compose.multicom.yaml"), "config", "--format", "json"],
        cwd=ROOT, env=env, text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "synthetic-username-value" not in result.stdout + result.stderr
    assert "synthetic-hash-value" not in result.stdout + result.stderr
    config = json.loads(result.stdout)
    assert set(config["services"]) == {"assistant"}
    service = config["services"]["assistant"]
    assert service["user"] == "65534:65534"
    assert "32123" in service["group_add"]
    assert service["environment"]["JOB_AGENT_ENABLED"] == "false"
    assert service["environment"]["JOB_AGENT_RUNNER_ENABLED"] == "false"
    assert service["environment"]["AUTH_USERNAME_FILE"] == "/run/secrets/auth_username"
    assert service["environment"]["AUTH_PASSWORD_HASH_FILE"] == "/run/secrets/auth_password_hash"
    assert service["environment"]["AUTH_SECRETS_GID"] == "32123"
    assert service["environment"]["AUTH_TRUSTED_ORIGINS"] == "http://127.0.0.1:8000"
    assert "AUTH_USERNAME" not in service["environment"]
    assert "AUTH_PASSWORD_HASH" not in service["environment"]
    assert {item["source"] for item in service["secrets"]} == {
        "auth_username", "auth_password_hash",
    }
    assert config["secrets"]["auth_username"]["file"] == str(username)
    assert config["secrets"]["auth_password_hash"]["file"] == str(password_hash)
    assert not service.get("ports")
    assert not service.get("volumes")
    assert service["read_only"] is True
