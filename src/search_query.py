import re

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class SearchQuery:
    original_query: str
    query: str
    current_information: bool


class CurrentInformationDetector:
    CURRENT_PATTERNS = (
        re.compile(
            r"\bsiste\s+nytt\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bnyeste\s+(?:nytt|nyheter|oppdatering"
            r"|oppdateringer|informasjon|versjon(?:en|er)?)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:siste|nyeste)\s+oppdatering(?:er)?\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\baktuell(?:e|t)?\s+"
            r"(?:status|informasjon|nyheter)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bstatus\s+(?:nå|i\s+dag)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bper\s+i\s+dag\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bakkurat\s+nå\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bden\s+siste\s+tiden\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bnylig(?:e)?\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bnår\s+(?:kommer|lanseres|slippes)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\ber\s+.+\s+(?:utgitt|lansert|tilgjengelig)"
            r"\s+(?:nå|ennå|i\s+dag)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\blatest\s+news\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\blatest\s+(?:update|updates|information"
            r"|version|release)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bcurrent\s+(?:status|information"
            r"|news|version)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bas\s+of\s+(?:today|now)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bright\s+now\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\brecent(?:ly)?\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bwhen\s+(?:is|will)\s+.+"
            r"\s+(?:release|launch|come\s+out)\b",
            re.IGNORECASE,
        ),
    )

    def is_current(
        self,
        user_input: str,
    ) -> bool:
        normalized_input = user_input.strip()

        if not normalized_input:
            return False

        return any(
            pattern.search(normalized_input)
            for pattern in self.CURRENT_PATTERNS
        )


class SearchQueryBuilder:
    TOPIC_PATTERNS = (
        re.compile(
            r"^hva\s+er\s+siste\s+nytt\s+om\s+",
            re.IGNORECASE,
        ),
        re.compile(
            r"^siste\s+nytt\s+om\s+",
            re.IGNORECASE,
        ),
        re.compile(
            r"^hva\s+er\s+nytt\s+om\s+",
            re.IGNORECASE,
        ),
        re.compile(
            r"^nyeste\s+nytt\s+om\s+",
            re.IGNORECASE,
        ),
        re.compile(
            r"^what(?:'s|\s+is)\s+the\s+latest"
            r"\s+news\s+(?:about|on)\s+",
            re.IGNORECASE,
        ),
        re.compile(
            r"^latest\s+news\s+(?:about|on)\s+",
            re.IGNORECASE,
        ),
    )

    def __init__(
        self,
        timezone_name: str = "Europe/Oslo",
        detector: CurrentInformationDetector | None = None,
    ):
        self.timezone_name = timezone_name
        self.detector = (
            detector
            if detector is not None
            else CurrentInformationDetector()
        )

    def _current_year(self) -> int:
        return datetime.now(
            ZoneInfo(self.timezone_name)
        ).year

    def _extract_news_topic(
        self,
        query: str,
    ) -> str | None:
        for pattern in self.TOPIC_PATTERNS:
            topic = pattern.sub(
                "",
                query,
                count=1,
            )

            if topic != query:
                cleaned_topic = topic.strip(
                    " \t\r\n?.!"
                )

                return cleaned_topic or None

        return None

    def build(
        self,
        user_input: str,
    ) -> SearchQuery:
        original_query = user_input.strip()

        if not original_query:
            raise ValueError(
                "Search query cannot be empty."
            )

        current_information = (
            self.detector.is_current(
                original_query
            )
        )

        if not current_information:
            return SearchQuery(
                original_query=original_query,
                query=original_query,
                current_information=False,
            )

        year = self._current_year()
        topic = self._extract_news_topic(
            original_query
        )

        if topic:
            search_query = (
                f"{topic} latest news {year}"
            )
        else:
            search_query = (
                f"{original_query} {year}"
            )

        return SearchQuery(
            original_query=original_query,
            query=search_query,
            current_information=True,
        )
