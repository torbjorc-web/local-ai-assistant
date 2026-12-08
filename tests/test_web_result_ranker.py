from src.web_result_ranker import (
    AuthorityRule,
    WebResultRanker,
)
from src.web_search import WebSearchResult


def test_ranker_prefers_specific_job_ad_over_careers_page_and_aggregator():
    from src.web_result_ranker import WebResultRanker
    from src.web_search import WebSearchResult

    results = [
        WebSearchResult(
            title="Ledige stillinger i Vy",
            url="https://www.vy.no/vygruppen/karriere-i-vy/ledige-stillinger",
            content="Karriere og ledige stillinger i Vygruppen",
        ),
        WebSearchResult(
            title="Utvikler innen agentisk KI og plattform - FINN.no",
            url="https://www.finn.no/job/ad/482308159",
            content="Vygruppen Utvikler innen agentisk KI og plattform",
        ),
        WebSearchResult(
            title="Utvikler for agentisk KI",
            url="https://www.jobleads.com/no/job/example",
            content="Vygruppen agentisk KI plattform",
        ),
    ]

    ranked = WebResultRanker().rank(
        results,
        query="Utvikler innen agentisk KI og plattform Vygruppen",
        current_information=True,
        max_results=3,
    )

    assert ranked[0].url == "https://www.finn.no/job/ad/482308159"


def test_current_results_prioritize_newer_date():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="Old Zelda announcement",
            url="https://example.com/old",
            content="Zelda announcement.",
            published_date=(
                "2026-09-08T12:00:00"
            ),
            source_score=5.0,
        ),
        WebSearchResult(
            title="New Zelda release update",
            url="https://example.com/new",
            content="Zelda was released.",
            published_date=(
                "2026-11-13T12:00:00"
            ),
            source_score=1.0,
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="Zelda latest news 2026",
        current_information=True,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://example.com/new"
    )


def test_non_current_results_do_not_prioritize_date():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="Ocarina history",
            url="https://example.com/history",
            content=(
                "History of Ocarina of Time."
            ),
            published_date=(
                "2020-01-01T12:00:00"
            ),
            source_score=10.0,
        ),
        WebSearchResult(
            title="Recent unrelated article",
            url="https://example.com/recent",
            content="Other information.",
            published_date=(
                "2026-11-30T12:00:00"
            ),
            source_score=1.0,
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query=(
            "Fortell historien til "
            "Ocarina of Time"
        ),
        current_information=False,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://example.com/history"
    )


def test_relevance_prefers_matching_title():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="General gaming news",
            url="https://example.com/general",
            content="GTA 6 mentioned once.",
            source_score=1.0,
        ),
        WebSearchResult(
            title="GTA 6 latest update",
            url="https://example.com/gta",
            content="Latest GTA 6 information.",
            source_score=1.0,
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="GTA 6 latest news 2026",
        current_information=True,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://example.com/gta"
    )


def test_removes_duplicate_urls():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="First",
            url="https://example.com/result",
            content="First result.",
        ),
        WebSearchResult(
            title="Duplicate",
            url="https://example.com/result/",
            content="Duplicate result.",
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="test",
        current_information=False,
        max_results=5,
    )

    assert len(ranked) == 1


def test_removes_invalid_urls():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="Invalid",
            url="http:///missing-host",
            content="Invalid result.",
        ),
        WebSearchResult(
            title="Valid",
            url="https://example.com/valid",
            content="Valid result.",
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="test",
        current_information=False,
        max_results=5,
    )

    assert [result.title for result in ranked] == [
        "Valid"
    ]


def test_limits_ranked_results():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title=f"Result {index}",
            url=(
                "https://example.com/"
                f"{index}"
            ),
            content="Content.",
        )
        for index in range(10)
    ]

    ranked = ranker.rank(
        results=results,
        query="result",
        current_information=False,
        max_results=3,
    )

    assert len(ranked) == 3


def test_official_topic_domain_receives_authority_priority():
    official = WebSearchResult(
        title="GTA 6 latest news",
        url="https://www.rockstargames.com/news",
        content="GTA 6 latest news.",
    )
    lookalike = WebSearchResult(
        title="GTA 6 latest news",
        url="https://rockstargames.com.attacker.test/news",
        content="GTA 6 latest news.",
        source_score=5.0,
        engines=(
            "engine-a",
            "engine-b",
            "engine-c",
            "engine-d",
        ),
    )

    ranked = WebResultRanker().rank(
        results=[lookalike, official],
        query="GTA 6 latest news",
        current_information=False,
        max_results=5,
    )

    assert ranked[0] == official


def test_custom_authority_rule_prioritizes_its_domain():
    ranker = WebResultRanker(
        authority_rules=(
            AuthorityRule(
                topic_terms=("zelda",),
                official_domains=("example.org",),
            ),
        )
    )
    official = WebSearchResult(
        title="Zelda update",
        url="https://news.example.org/zelda",
        content="Official Zelda news.",
    )
    other = WebSearchResult(
        title="Zelda update",
        url="https://example.net/zelda",
        content="Zelda news.",
        source_score=5.0,
    )

    ranked = ranker.rank(
        results=[other, official],
        query="Zelda latest news",
        current_information=False,
        max_results=5,
    )

    assert ranked[0] == official


def test_official_gta_source_outranks_newer_third_party():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title="GTA 6 update today",
            url=(
                "https://example.com/"
                "gta-update"
            ),
            content=(
                "A recent GTA 6 report."
            ),
            published_date=(
                "2026-12-01T08:00:00+00:00"
            ),
        ),
        WebSearchResult(
            title=(
                "Grand Theft Auto VI: "
                "Out Now"
            ),
            url=(
                "https://www.rockstargames.com/"
                "VI/out-now"
            ),
            content=(
                "Grand Theft Auto VI "
                "is now available."
            ),
            published_date=(
                "2026-11-19T08:00:00+00:00"
            ),
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="GTA 6 latest news 2026",
        current_information=True,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://www.rockstargames.com/"
        "VI/out-now"
    )


def test_official_zelda_source_outranks_reddit():
    ranker = WebResultRanker()

    results = [
        WebSearchResult(
            title=(
                "Ocarina of Time "
                "discussion"
            ),
            url=(
                "https://www.reddit.com/"
                "r/nintendo/example"
            ),
            content=(
                "Discussion about Zelda."
            ),
            published_date=(
                "2026-11-11T08:00:00+00:00"
            ),
        ),
        WebSearchResult(
            title=(
                "The Legend of Zelda: "
                "Ocarina of Time"
            ),
            url=(
                "https://www.nintendo.com/"
                "games/ocarina-of-time"
            ),
            content=(
                "Official release "
                "information."
            ),
            published_date=(
                "2026-11-05T08:00:00+00:00"
            ),
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query="Zelda latest news 2026",
        current_information=True,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://www.nintendo.com/"
        "games/ocarina-of-time"
    )


def test_authority_rules_are_configurable():
    ranker = WebResultRanker(
        authority_rules=(
            AuthorityRule(
                topic_terms=(
                    "example product",
                ),
                official_domains=(
                    "official.example",
                ),
            ),
        )
    )

    results = [
        WebSearchResult(
            title="Third-party report",
            url=(
                "https://news.example/"
                "report"
            ),
            content="Recent report.",
            published_date=(
                "2026-12-01T08:00:00+00:00"
            ),
        ),
        WebSearchResult(
            title="Official product page",
            url=(
                "https://official.example/"
                "product"
            ),
            content="Official information.",
            published_date=(
                "2026-11-01T08:00:00+00:00"
            ),
        ),
    ]

    ranked = ranker.rank(
        results=results,
        query=(
            "example product latest news"
        ),
        current_information=True,
        max_results=5,
    )

    assert ranked[0].url == (
        "https://official.example/product"
    )
