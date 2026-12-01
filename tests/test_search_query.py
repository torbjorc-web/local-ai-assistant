from datetime import datetime

import src.search_query as search_query_module
from src.search_query import (
    CurrentInformationDetector,
    SearchQueryBuilder,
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


def test_builds_current_gta_6_query(
    monkeypatch,
):
    monkeypatch.setattr(
        search_query_module,
        "datetime",
        FakeDateTime,
    )

    builder = SearchQueryBuilder()

    result = builder.build(
        "Hva er siste nytt om GTA 6?"
    )

    assert result.original_query == (
        "Hva er siste nytt om GTA 6?"
    )
    assert result.query == (
        "GTA 6 latest news 2026"
    )
    assert result.current_information is True


def test_builds_current_zelda_query(
    monkeypatch,
):
    monkeypatch.setattr(
        search_query_module,
        "datetime",
        FakeDateTime,
    )

    builder = SearchQueryBuilder()

    result = builder.build(
        "Hva er siste nytt om Zelda?"
    )

    assert result.query == (
        "Zelda latest news 2026"
    )
    assert result.current_information is True


def test_preserves_non_current_query():
    builder = SearchQueryBuilder()

    result = builder.build(
        "Fortell historien til Ocarina of Time"
    )

    assert result.query == (
        "Fortell historien til Ocarina of Time"
    )
    assert result.current_information is False


def test_supports_english_current_query(
    monkeypatch,
):
    monkeypatch.setattr(
        search_query_module,
        "datetime",
        FakeDateTime,
    )

    builder = SearchQueryBuilder()

    result = builder.build(
        "What's the latest news about GTA 6?"
    )

    assert result.query == (
        "GTA 6 latest news 2026"
    )
    assert result.current_information is True


def test_adds_year_to_current_query_without_news_topic(
    monkeypatch,
):
    monkeypatch.setattr(
        search_query_module,
        "datetime",
        FakeDateTime,
    )

    result = SearchQueryBuilder().build(
        "Når lanseres GTA 6?"
    )

    assert result.query == (
        "Når lanseres GTA 6? 2026"
    )
    assert result.current_information is True


def test_detects_general_norwegian_current_queries():
    detector = CurrentInformationDetector()

    current_queries = [
        "Hva er aktuell status for Python?",
        "Hva har skjedd den siste tiden?",
        "Når lanseres neste Xbox?",
        "Er spillet tilgjengelig nå?",
        "Hva er den nyeste versjonen?",
        "Har det kommet noen oppdateringer nylig?",
        "Hva vet vi per i dag?",
    ]

    for query in current_queries:
        assert detector.is_current(query) is True


def test_detects_general_english_current_queries():
    detector = CurrentInformationDetector()

    current_queries = [
        "What is the current status of Python?",
        "What is the latest version?",
        "Has anything changed recently?",
        "When will the next Xbox launch?",
        "What do we know as of today?",
    ]

    for query in current_queries:
        assert detector.is_current(query) is True


def test_does_not_mark_historical_queries_as_current():
    detector = CurrentInformationDetector()

    non_current_queries = [
        "Fortell historien til Ocarina of Time",
        "Hva er GTA 6?",
        "Forklar Python decorators",
        "Hvordan fungerer Civilization?",
        "Who created The Legend of Zelda?",
    ]

    for query in non_current_queries:
        assert detector.is_current(query) is False


def test_empty_query_is_not_current():
    detector = CurrentInformationDetector()

    assert detector.is_current("") is False
    assert detector.is_current("   ") is False


def test_general_current_query_keeps_question_and_adds_year(
    monkeypatch,
):
    monkeypatch.setattr(
        search_query_module,
        "datetime",
        FakeDateTime,
    )

    builder = SearchQueryBuilder()

    result = builder.build(
        "Hva er aktuell status for Python?"
    )

    assert result.query == (
        "Hva er aktuell status for Python? 2026"
    )
    assert result.current_information is True


def test_builder_uses_injected_detector():
    class FakeDetector:
        def is_current(self, user_input):
            assert user_input == "Test query"
            return True

    builder = SearchQueryBuilder(
        detector=FakeDetector()
    )

    result = builder.build(
        "Test query"
    )

    assert result.current_information is True
