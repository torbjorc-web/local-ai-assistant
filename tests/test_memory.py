from src.memory import Memory


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False

    def execute(self, *_args):
        return self

    def fetchall(self):
        return self.rows


def test_tokenize_removes_stopwords():
    memory = Memory()

    tokens = memory._tokenize(
        "Hva vet du om Python og maskinlæring?"
    )

    assert "python" in tokens
    assert "maskinlæring" in tokens
    assert "hva" not in tokens
    assert "du" not in tokens


def test_keyword_similarity_matching_topic():
    memory = Memory()

    score = memory._keyword_similarity(
        "Hvilke spill liker jeg?",
        "Jeg liker Zelda-spillene.",
    )

    assert score > 0


def test_keyword_similarity_unrelated_topic():
    memory = Memory()

    score = memory._keyword_similarity(
        "Hvilke spill liker jeg?",
        "Jeg programmerer i Python.",
    )

    assert score == 0.0


def test_search_memories_filters_by_agent_id(monkeypatch):
    memory = Memory()

    monkeypatch.setattr(
        memory,
        "_connect",
        lambda: FakeConnection(
            [
                (
                    1,
                    "project",
                    "Timeplan bruker React.",
                    "[1.0, 0.0]",
                )
            ]
        ),
    )

    results = memory.search_memories(
        query="Timeplan",
        query_embedding=[1.0, 0.0],
        embedding_model="test-model",
        agent_id="timeplan",
    )

    assert len(results) == 1
    assert results[0]["content"] == "Timeplan bruker React."