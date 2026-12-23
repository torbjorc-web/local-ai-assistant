import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def _compose_test_environment(tmp_path):
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(
        "MULTICOM_OLLAMA_HOST=http://192.0.2.10:11434\n"
        f"MULTICOM_AUTH_USERNAME_SECRET_FILE={tmp_path / 'username'}\n"
        f"MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE={tmp_path / 'password-hash'}\n"
        "MULTICOM_AUTH_SECRETS_GID=32123\n",
        encoding="utf-8",
    )
    allowed = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME",
        "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG",
        "DOCKER_CLI_PLUGIN_EXTRA_DIRS", "APPDATA", "LOCALAPPDATA", "TEMP",
        "TMP", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
        "COMSPEC", "HOMEDRIVE", "HOMEPATH",
    }
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in allowed
    }
    env["HOME"] = str(tmp_path)
    return env_file, env


def test_compose_environment_preserves_windows_plugin_paths_without_secrets(
    monkeypatch, tmp_path,
):
    monkeypatch.setenv("PROGRAMFILES", r"C:\Program Files\Docker")
    monkeypatch.setenv("PROGRAMW6432", r"C:\Program Files")
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "docker-config"))
    monkeypatch.setenv("DOCKER_CLI_PLUGIN_EXTRA_DIRS", str(tmp_path / "plugins"))
    monkeypatch.setenv("UNRELATED_PRODUCTION_TOKEN", "must-not-copy")

    env_file, env = _compose_test_environment(tmp_path)

    assert env["PROGRAMFILES"] == r"C:\Program Files\Docker"
    assert env["PROGRAMW6432"] == r"C:\Program Files"
    assert env["DOCKER_CONFIG"] == str(tmp_path / "docker-config")
    assert env["DOCKER_CLI_PLUGIN_EXTRA_DIRS"] == str(tmp_path / "plugins")
    assert "UNRELATED_PRODUCTION_TOKEN" not in env
    assert "MULTICOM_OLLAMA_HOST=http://192.0.2.10:11434" in env_file.read_text(
        encoding="utf-8"
    )


def test_compose_uses_file_secrets_and_explicit_access_group(tmp_path):
    username = tmp_path / "username"
    password_hash = tmp_path / "password-hash"
    username.write_text("synthetic-username-value", encoding="utf-8")
    password_hash.write_text("synthetic-hash-value", encoding="utf-8")
    env_file, env = _compose_test_environment(tmp_path)

    result = subprocess.run(
        ["docker", "compose", "--env-file", str(env_file), "-f",
         str(ROOT / "compose.multicom.yaml"), "config", "--format", "json"],
        cwd=ROOT, env=env, text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "synthetic-username-value" not in result.stdout + result.stderr
    assert "synthetic-hash-value" not in result.stdout + result.stderr
    config = json.loads(result.stdout)
    assert set(config["services"]) == {"assistant"}
    service = config["services"]["assistant"]
    assert service["user"] == "10001:10001"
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
    assert service["ports"] == [{
        "mode": "ingress",
        "target": 8000,
        "published": "8000",
        "host_ip": "127.0.0.1",
        "protocol": "tcp",
    }]
    assert not service.get("volumes")
    assert service["read_only"] is True
