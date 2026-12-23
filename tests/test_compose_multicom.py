import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose.multicom.yaml"


def resolved_config(tmp_path, *, ollama_host="http://ollama:11434"):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "MULTICOM_AUTH_USERNAME_SECRET_FILE": str(tmp_path / "synthetic-username"),
        "MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE": str(tmp_path / "synthetic-hash"),
        "MULTICOM_AUTH_SECRETS_GID": "32123",
    }
    if ollama_host is not None:
        env["MULTICOM_OLLAMA_HOST"] = ollama_host
    return subprocess.run(
        [
            "docker", "compose", "--env-file", os.devnull,
            "-f", str(COMPOSE), "config", "--format", "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_multicom_compose_is_standalone_and_closed(tmp_path):
    result = resolved_config(tmp_path)
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)

    assert set(config["services"]) == {"assistant"}
    assistant = config["services"]["assistant"]
    assert assistant["image"] == "local-ai-assistant:multicom-main-6a018e6-20261223-0642"
    assert assistant["pull_policy"] == "never"
    assert not assistant.get("build")
    assert assistant["environment"] == {
        "MODEL": "qwen3:4b-instruct",
        "AGENT_MODEL": "qwen3:4b-instruct",
        "ODA_ENABLED": "false",
        "JOB_AGENT_ENABLED": "false",
        "JOB_AGENT_RUNNER_ENABLED": "false",
        "OLLAMA_HOST": "http://ollama:11434",
        "AUTH_TRUSTED_ORIGINS": "http://127.0.0.1:8000",
        "AUTH_USERNAME_FILE": "/run/secrets/auth_username",
        "AUTH_PASSWORD_HASH_FILE": "/run/secrets/auth_password_hash",
        "AUTH_SECRETS_GID": "32123",
    }
    assert assistant["command"] == [
        "python", "-m", "uvicorn", "src.api:app",
        "--host", "0.0.0.0", "--port", "8000",
    ]
    assert assistant["ports"] == [{
        "mode": "ingress",
        "target": 8000,
        "published": "8000",
        "host_ip": "127.0.0.1",
        "protocol": "tcp",
    }]
    assert not assistant.get("expose")
    assert not assistant.get("volumes")
    assert not assistant.get("env_file")
    assert not assistant.get("privileged", False)
    assert assistant.get("network_mode") != "host"
    assert assistant["read_only"] is True
    assert assistant["user"] == "10001:10001"
    assert assistant["group_add"] == ["32123"]
    assert {secret["source"] for secret in assistant["secrets"]} == {
        "auth_username", "auth_password_hash",
    }
    assert "ALL" in assistant["cap_drop"]
    assert "no-new-privileges:true" in assistant["security_opt"]
    assert set(assistant["networks"]) == {"ollama_bridge"}
    assert set(config["networks"]) == {"ollama_bridge"}
    assert not config.get("volumes")
    assert set(config["secrets"]) == {"auth_username", "auth_password_hash"}
    assert config["networks"]["ollama_bridge"]["external"] is True
    assert config["networks"]["ollama_bridge"]["name"] == "multicom-ai-net"
    assert set(assistant["tmpfs"]) == {
        "/app/data:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001",
        "/tmp:rw,nosuid,nodev,noexec,mode=1777",
    }


@pytest.mark.parametrize("ollama_host", [None, ""])
def test_multicom_compose_requires_an_explicit_ollama_address(tmp_path, ollama_host):
    result = resolved_config(tmp_path, ollama_host=ollama_host)

    assert result.returncode != 0
    assert "MULTICOM_OLLAMA_HOST" in result.stderr
