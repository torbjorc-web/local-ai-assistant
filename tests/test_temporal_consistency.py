from datetime import datetime

import src.temporal_consistency as temporal_module
from src.temporal_consistency import (
    TemporalConsistencyPass,
)


class FakeDateTime:
    @classmethod
    def now(cls, tz):
        assert tz.key == "Europe/Oslo"

        return datetime(
            2026,
            12,
            1,
            12,
            0,
            tzinfo=tz,
        )


def test_build_messages_uses_oslo_date_and_source_context(
    monkeypatch,
):
    monkeypatch.setattr(
        temporal_module,
        "datetime",
        FakeDateTime,
    )

    messages = TemporalConsistencyPass().build_messages(
        draft="The game will launch on November 5, 2026.",
        source_context="The game launched on November 5, 2026.",
    )

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert (
        "Dagens dato i Europe/Oslo er 2026-12-01."
        in messages[0]["content"]
    )
    assert (
        "Returner bare det ferdige svaret."
        in messages[0]["content"]
    )
    assert messages[1]["role"] == "user"
    assert "KILDEKONTEKST\n" in messages[1]["content"]
    assert (
        "The game launched on November 5, 2026."
        in messages[1]["content"]
    )
    assert (
        "The game will launch on November 5, 2026."
        in messages[1]["content"]
    )


class FakeDateTime:
    @classmethod
    def now(cls, tz):
        assert tz.key == "Europe/Oslo"

        return datetime(
            2026,
            12,
            1,
            12,
            0,
            tzinfo=tz,
        )


def test_current_date_uses_europe_oslo(
    monkeypatch,
):
    monkeypatch.setattr(
        temporal_module,
        "datetime",
        FakeDateTime,
    )

    consistency_pass = (
        TemporalConsistencyPass()
    )

    assert (
        consistency_pass.current_date()
        == "2026-12-01"
    )


def test_review_prompt_requires_past_tense(
    monkeypatch,
):
    monkeypatch.setattr(
        temporal_module,
        "datetime",
        FakeDateTime,
    )

    consistency_pass = (
        TemporalConsistencyPass()
    )

    messages = consistency_pass.build_messages(
        draft=(
            "Spillet blir lansert "
            "5. november 2026."
        ),
        source_context=(
            "Release Date: 5 November 2026"
        ),
    )

    prompt = messages[0]["content"]

    assert "Europe/Oslo er 2026-12-01" in prompt
    assert "Bruk fortidsform" in prompt
    assert "blir lansert" in prompt
    assert "Ikke legg til nye opplysninger" in prompt


def test_current_date_uses_europe_oslo(
    monkeypatch,
):
    monkeypatch.setattr(
        temporal_module,
        "datetime",
        FakeDateTime,
    )

    consistency_pass = (
        TemporalConsistencyPass()
    )

    assert (
        consistency_pass.current_date()
        == "2026-12-01"
    )


def test_review_prompt_requires_past_tense(
    monkeypatch,
):
    monkeypatch.setattr(
        temporal_module,
        "datetime",
        FakeDateTime,
    )

    consistency_pass = (
        TemporalConsistencyPass()
    )

    messages = consistency_pass.build_messages(
        draft=(
            "Spillet blir lansert "
            "5. november 2026."
        ),
        source_context=(
            "Release Date: 5 November 2026"
        ),
    )

    prompt = messages[0]["content"]

    assert "Europe/Oslo er 2026-12-01" in prompt
    assert "Bruk fortidsform" in prompt
    assert "blir lansert" in prompt
    assert "Ikke legg til nye opplysninger" in prompt
