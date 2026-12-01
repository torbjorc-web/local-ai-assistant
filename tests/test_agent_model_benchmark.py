import sys
from types import SimpleNamespace

import pytest

from scripts.benchmark_agent_models import (
    OllamaChatModel,
    RunResult,
    summarize,
    validate_models,
)


@pytest.mark.parametrize(
    ("configured_host", "expected_host"),
    [
        (None, "http://ollama:11434"),
        ("http://custom-ollama:11434", "http://custom-ollama:11434"),
    ],
)
def test_ollama_client_uses_configured_host(
    monkeypatch,
    capsys,
    configured_host,
    expected_host,
):
    observed_hosts = []

    class FakeClient:
        def __init__(self, *, host):
            observed_hosts.append(host)

        def chat(self, **kwargs):
            return kwargs

        def list(self):
            return SimpleNamespace(
                models=[SimpleNamespace(model="gemma3:4b")]
            )

    monkeypatch.setitem(
        sys.modules,
        "ollama",
        SimpleNamespace(Client=FakeClient),
    )
    if configured_host is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", configured_host)

    client = OllamaChatModel(temperature=0.25, seed=7)
    response = client.chat(
        model="gemma3:4b",
        messages=[{"role": "user", "content": "Hi"}],
        tools=[],
    )
    validate_models(["gemma3:4b"])

    assert observed_hosts == [expected_host, expected_host]
    assert response["options"] == {"temperature": 0.25, "seed": 7}
    assert capsys.readouterr().out.splitlines() == [
        f"Ollama host: {expected_host}",
        "Models: gemma3:4b",
    ]


def test_validate_models_rejects_models_missing_from_ollama(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    class FakeClient:
        def __init__(self, *, host):
            assert host == "http://ollama:11434"

        def list(self):
            return SimpleNamespace(
                models=[SimpleNamespace(model="gemma3:4b")]
            )

    monkeypatch.setitem(
        sys.modules,
        "ollama",
        SimpleNamespace(Client=FakeClient),
    )

    with pytest.raises(
        RuntimeError,
        match="Models missing from Docker Ollama: qwen3:8b",
    ):
        validate_models(["gemma3:4b", "qwen3:8b"])


def test_summarize_groups_models_and_calculates_rates():
    results = [
        RunResult("gemma3:4b", "a", 1, True, True, True, [], 1, 1.0, "4", None),
        RunResult("gemma3:4b", "b", 1, False, False, True, [], 1, 3.0, "x", None),
        RunResult("qwen3:8b-q4_K_M", "a", 1, True, True, True, [], 2, 2.0, "ok", None),
    ]
    rows = summarize(results)
    gemma = next(row for row in rows if row["model"] == "gemma3:4b")
    assert gemma["runs"] == 2
    assert gemma["passes"] == 1
    assert gemma["pass_rate"] == 0.5
    assert gemma["tool_behavior_rate"] == 0.5
    assert gemma["answer_rate"] == 1.0
    assert gemma["mean_seconds"] == 2.0


def test_summarize_keeps_models_separate():
    results = [
        RunResult("gemma3:4b", "a", 1, True, True, True, [], 1, 1.0, "", None),
        RunResult("qwen3:8b-q4_K_M", "a", 1, False, False, False, [], None, 2.0, "", "error"),
    ]
    rows = summarize(results)
    assert [row["model"] for row in rows] == ["gemma3:4b", "qwen3:8b-q4_K_M"]
