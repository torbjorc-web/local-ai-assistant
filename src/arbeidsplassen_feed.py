import json
import os
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class ArbeidsplassenJobProvider:
    def __init__(
        self,
        base_url="https://pam-stilling-feed.nav.no",
        opener=urlopen,
        timeout=30.0,
        token=None,
        start_path="/api/v1/feed",
        max_pages_per_poll=20,
        cursor=None,
    ):
        self.base_url = base_url.rstrip("/")
        self.opener = opener
        self.timeout = timeout
        self.token = (
            token
            if token is not None
            else os.getenv("ARBEIDSPLASSEN_FEED_TOKEN")
        )
        self.start_path = start_path
        self.max_pages_per_poll = max_pages_per_poll
        self.inactive_uuids = []
        self._bootstrapped = False
        self.cursor = cursor

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
        }

        if self.token is not None:
            headers["Authorization"] = (
                f"Bearer {self.token}"
            )

        return headers

    def _resolve_url(self, url: str) -> str:
        return urljoin(
            f"{self.base_url}/",
            url,
        )

    def _open_json(
        self,
        url: str,
    ) -> dict | None:
        request = Request(
            url,
            headers=self._headers(),
        )

        try:
            with self.opener(
                request,
                timeout=self.timeout,
            ) as response:
                if getattr(response, "status", None) == 304:
                    return None

                return json.loads(
                    response.read().decode("utf-8")
                )
        except HTTPError as error:
            if error.code == 304:
                return None
            raise

    def fetch_feed(
        self,
        *,
        profile: dict | None = None,
    ) -> list[dict]:
        candidates = []
        self.inactive_uuids = []
        path = (
            self.cursor
            if self.cursor is not None
            else (
                f"{self.start_path}?last=true"
                if not self._bootstrapped
                else self.start_path
            )
        )

        for _ in range(
            self.max_pages_per_poll
        ):
            feed_payload = self._open_json(
                self._resolve_url(path)
            )

            if feed_payload is None:
                break

            active_items = []

            for item in feed_payload.get(
                "items",
                [],
            ):
                feed_entry = item.get(
                    "_feed_entry",
                    {},
                )
                uuid = (
                    feed_entry.get("uuid")
                    or item.get("id")
                )

                if feed_entry.get("status") != "ACTIVE":
                    if uuid:
                        self.inactive_uuids.append(
                            str(uuid)
                        )
                    continue

                active_items.append(item)

            normalized_payload = {
                "items": [
                    {
                        **normalized_item,
                        "url": self._resolve_url(
                            normalized_item["url"]
                        )
                        if normalized_item.get("url")
                        else normalized_item.get("url"),
                    }
                    for normalized_item in active_items
                ],
            }

            candidates.extend(
                self.normalize_feed(
                    normalized_payload,
                    profile=profile,
                )
            )

            next_url = feed_payload.get(
                "next_url"
            )

            if not next_url:
                break

            path = next_url
            self.cursor = next_url

        self._bootstrapped = True

        return candidates

    def fetch_feed_entry(
        self,
        entry_url: str,
    ) -> dict:
        payload = self._open_json(
            self._resolve_url(entry_url)
        )

        if payload is None:
            return {}

        if "ad_content" in payload:
            return payload["ad_content"]

        if "json" in payload:
            return payload["json"]

        return payload

    def normalize_feed(
        self,
        feed_payload: dict,
        profile: dict | None = None,
    ) -> list[dict]:
        candidates = []

        for item in feed_payload.get("items", []):
            feed_entry = item.get("_feed_entry", {})

            if feed_entry.get("status") != "ACTIVE":
                continue

            if profile is not None:
                title = str(
                    feed_entry.get("title")
                    or item.get("title")
                    or ""
                ).lower()
                preferred_roles = [
                    str(role).lower()
                    for role in profile.get(
                        "preferred_roles",
                        [],
                    )
                ]

                location = str(
                    feed_entry.get("municipal")
                    or ""
                ).lower()
                preferred_locations = [
                    str(preferred).lower()
                    for preferred in profile.get(
                        "preferred_locations",
                        [],
                    )
                ]

                role_matches = any(
                    role in title
                    for role in preferred_roles
                )
                location_matches = any(
                    preferred in location
                    for preferred in preferred_locations
                )

                if not role_matches or not location_matches:
                    continue

            candidate = {
                "source": "arbeidsplassen",
                "title": item["title"],
                "url": item["url"],
                "content": item["content_text"],
            }

            source_id = (
                feed_entry.get("uuid")
                or item.get("id")
            )
            if source_id:
                candidate["source_id"] = str(source_id)

            candidates.append(candidate)

        return candidates

    def normalize_feed_ad(
        self,
        feed_ad: dict,
    ) -> dict:
        work_locations = feed_ad.get(
            "workLocations",
            [],
        )
        location = ""

        if work_locations:
            first_location = work_locations[0]
            location = (
                first_location.get("municipal")
                or first_location.get("city")
                or ""
            )

        return {
            "position": (
                feed_ad.get("title")
                or feed_ad.get("jobtitle")
            ),
            "company": feed_ad.get(
                "employer",
                {},
            ).get("name"),
            "location": location,
            "deadline": feed_ad.get("applicationDue"),
            "url": (
                feed_ad.get("sourceurl")
                or feed_ad.get("applicationUrl")
                or feed_ad.get("link")
            ),
            "description": feed_ad.get("description"),
        }

    def fetch_job_ad(
        self,
        feed_line: dict,
    ) -> dict:
        feed_ad = self.fetch_feed_entry(
            feed_line["url"]
        )

        return self.normalize_feed_ad(feed_ad)
