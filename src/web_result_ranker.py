import re

from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

from src.web_search import WebSearchResult


@dataclass(frozen=True)
class AuthorityRule:
    topic_terms: tuple[str, ...]
    official_domains: tuple[str, ...]


DEFAULT_AUTHORITY_RULES = (
    AuthorityRule(
        topic_terms=(
            "gta",
            "gta 6",
            "gta vi",
            "grand theft auto",
        ),
        official_domains=(
            "rockstargames.com",
        ),
    ),
    AuthorityRule(
        topic_terms=(
            "zelda",
            "ocarina of time",
            "tears of the kingdom",
            "breath of the wild",
        ),
        official_domains=(
            "nintendo.com",
        ),
    ),
)


class WebResultRanker:
    def __init__(
        self,
        authority_rules: tuple[
            AuthorityRule,
            ...
        ] = DEFAULT_AUTHORITY_RULES,
    ):
        self.authority_rules = authority_rules

    def _query_terms(
        self,
        query: str,
    ) -> set[str]:
        return {
            term.lower()
            for term in re.findall(
                r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+",
                query,
            )
            if len(term) >= 2
        }

    def _hostname(
        self,
        url: str,
    ) -> str:
        hostname = (
            urlparse(url).hostname
            or ""
        ).lower()

        if hostname.startswith("www."):
            hostname = hostname[4:]

        return hostname

    def _matches_domain(
        self,
        hostname: str,
        domain: str,
    ) -> bool:
        return (
            hostname == domain
            or hostname.endswith(
                f".{domain}"
            )
        )

    def _authority_score(
        self,
        result: WebSearchResult,
        query: str,
    ) -> float:
        normalized_query = query.lower()
        hostname = self._hostname(
            result.url
        )

        score = 0.0

        for rule in self.authority_rules:
            topic_matches = any(
                topic in normalized_query
                for topic in rule.topic_terms
            )

            if not topic_matches:
                continue

            official_match = any(
                self._matches_domain(
                    hostname,
                    domain,
                )
                for domain
                in rule.official_domains
            )

            if official_match:
                score = max(
                    score,
                    8.0,
                )

        if hostname.endswith(".gov"):
            score = max(score, 6.0)

        if hostname.endswith(".edu"):
            score = max(score, 4.0)

        return score

    def _relevance_score(
        self,
        result: WebSearchResult,
        query_terms: set[str],
    ) -> float:
        if not query_terms:
            return 0.0

        title = result.title.lower()
        content = result.content.lower()

        title_matches = sum(
            term in title
            for term in query_terms
        )

        content_matches = sum(
            term in content
            for term in query_terms
        )

        return (
            title_matches * 1.5
            + content_matches * 0.25
        )

    def _published_datetime(
        self,
        published_date: str | None,
    ) -> datetime | None:
        if not published_date:
            return None

        normalized = published_date.replace(
            "Z",
            "+00:00",
        )

        try:
            parsed = datetime.fromisoformat(
                normalized
            )
        except ValueError:
            return None

        if parsed.tzinfo is None:
            parsed = parsed.replace(
                tzinfo=timezone.utc
            )

        return parsed

    def _freshness_score(
        self,
        published_date: str | None,
        current_information: bool,
    ) -> float:
        if not current_information:
            return 0.0

        published = self._published_datetime(
            published_date
        )

        if published is None:
            return 0.0

        now = datetime.now(
            timezone.utc
        )

        age_days = max(
            0,
            (now - published).days,
        )

        if age_days <= 7:
            return 4.0

        if age_days <= 30:
            return 3.0

        if age_days <= 90:
            return 2.0

        if age_days <= 365:
            return 1.0

        return 0.0

    def _engine_score(
        self,
        result: WebSearchResult,
    ) -> float:
        return min(
            len(result.engines) * 0.5,
            2.0,
        )

    def _source_score(
        self,
        result: WebSearchResult,
    ) -> float:
        return min(
            max(result.source_score, 0.0),
            5.0,
        ) * 0.25

    def _total_score(
        self,
        result: WebSearchResult,
        query: str,
        query_terms: set[str],
        current_information: bool,
    ) -> float:
        return (
            self._authority_score(
                result,
                query,
            )
            + self._relevance_score(
                result,
                query_terms,
            )
            + self._freshness_score(
                result.published_date,
                current_information,
            )
            + self._engine_score(result)
            + self._source_score(result)
        )

    def _has_valid_url(
        self,
        url: str,
    ) -> bool:
        parsed = urlparse(url)

        return (
            parsed.scheme in {
                "http",
                "https",
            }
            and bool(parsed.netloc)
        )

    def rank(
        self,
        results: list[WebSearchResult],
        query: str,
        current_information: bool,
        max_results: int,
    ) -> list[WebSearchResult]:
        query_terms = self._query_terms(query)

        unique_results = []
        seen_urls = set()

        for result in results:
            if not self._has_valid_url(
                result.url
            ):
                continue

            normalized_url = (
                result.url
                .rstrip("/")
                .lower()
            )

            if normalized_url in seen_urls:
                continue

            seen_urls.add(normalized_url)
            unique_results.append(result)

        ranked_results = sorted(
            unique_results,
            key=lambda result: (
                self._total_score(
                    result,
                    query,
                    query_terms,
                    current_information,
                ),
                self._authority_score(
                    result,
                    query,
                ),
                self._freshness_score(
                    result.published_date,
                    current_information,
                ),
            ),
            reverse=True,
        )

        return ranked_results[:max_results]
