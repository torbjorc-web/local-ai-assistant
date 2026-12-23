import importlib

import src.config as config


def test_default_models(monkeypatch):
    for name in ("MODEL", "AGENT_MODEL", "EMBEDDING_MODEL"):
        monkeypatch.delenv(name, raising=False)

    importlib.reload(config)

    assert config.MODEL == "gemma3:4b"
    assert config.AGENT_MODEL == "qwen3:8b-q4_K_M"
    assert config.EMBEDDING_MODEL == "embeddinggemma"


def test_agent_model_can_be_overridden_by_environment(monkeypatch):
    monkeypatch.setenv("MODEL", "gemma3:12b")
    monkeypatch.setenv("AGENT_MODEL", "qwen3:14b")
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")

    importlib.reload(config)

    assert config.MODEL == "gemma3:12b"
    assert config.AGENT_MODEL == "qwen3:14b"
    assert config.EMBEDDING_MODEL == "nomic-embed-text"

    monkeypatch.delenv("MODEL")
    monkeypatch.delenv("AGENT_MODEL")
    monkeypatch.delenv("EMBEDDING_MODEL")
    importlib.reload(config)


def test_project_root_can_be_overridden_by_environment(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv(
        "PROJECT_ROOT",
        str(tmp_path),
    )

    importlib.reload(config)

    assert config.PROJECT_ROOT == tmp_path

    monkeypatch.delenv("PROJECT_ROOT")
    importlib.reload(config)


def test_oda_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ODA_ENABLED", raising=False)

    assert config.oda_enabled() is False


def test_oda_can_be_enabled_explicitly(monkeypatch):
    monkeypatch.setenv("ODA_ENABLED", "true")

    assert config.oda_enabled() is True
