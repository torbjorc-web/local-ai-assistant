import json
import os
from urllib.request import Request, urlopen


class ArbeidsplassenJobProvider:
    def __init__(
        self,
        base_url="https://arbeidsplassen.nav.no",
        opener=urlopen,
        timeout=30.0,
        token=None,
    ):
        self.base_url = base_url.rstrip("/")
        self.opener = opener
        self.timeout = timeout
        self.token = (
            token
            if token is not None
            else os.getenv("ARBEIDSPLASSEN_FEED_TOKEN")
        )

    def fetch_feed(
        self,
        *,
        profile: dict | None = None,
    ) -> list[dict]:
        headers = {
            "Accept": "application/json",
        }

        if self.token is not None:
            headers["Authorization"] = (
                f"Bearer {self.token}"
            )

        request = Request(
            f"{self.base_url}/api/v1/feed",
            headers=headers,
        )

        with self.opener(
            request,
            timeout=self.timeout,
        ) as response:
            feed_payload = json.loads(
                response.read().decode("utf-8")
            )

        return self.normalize_feed(
            feed_payload,
            profile=profile,
        )

    def fetch_feed_entry(
        self,
        entry_url: str,
    ) -> dict:
        headers = {
            "Accept": "application/json",
        }

        if self.token is not None:
            headers["Authorization"] = (
                f"Bearer {self.token}"
            )

        request = Request(
            entry_url,
            headers=headers,
        )

        with self.opener(
            request,
            timeout=self.timeout,
        ) as response:
            payload = json.loads(
                response.read().decode("utf-8")
            )

        return payload["ad_content"]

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

            candidates.append(
                {
                    "source": "arbeidsplassen",
                    "title": item["title"],
                    "url": item["url"],
                    "content": item["content_text"],
                }
            )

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
            "position": feed_ad.get("title"),
            "company": feed_ad.get(
                "employer",
                {},
            ).get("name"),
            "location": location,
            "deadline": feed_ad.get("applicationDue"),
            "url": (
                feed_ad.get("sourceurl")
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
