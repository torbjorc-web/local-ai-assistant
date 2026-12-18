import json
import os
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from src.services.job_filters import geography_decision


ENGLISH_ROLE_TERMS = (
    "full stack developer",
    "data analyst",
)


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
        def open_request(token):
            headers = {"Accept": "application/json"}

            if token:
                headers["Authorization"] = f"Bearer {token}"

            request = Request(url, headers=headers)

            with self.opener(
                request,
                timeout=self.timeout,
            ) as response:
                if getattr(response, "status", None) == 304:
                    return None

                return json.loads(
                    response.read().decode("utf-8")
                )

        try:
            return open_request(self.token)

        except HTTPError as error:
            if error.code == 304:
                return None

            if error.code != 401:
                raise

        public_token_url = (
            f"{self.base_url}/api/publicToken"
        )

        request = Request(public_token_url)

        with self.opener(
            request,
            timeout=self.timeout,
        ) as response:
            text = response.read().decode("utf-8")

        lines = text.strip().splitlines()
        public_token = lines[-1].strip() if lines else ""

        if not public_token:
            raise ValueError("Public feed token is empty")

        return open_request(public_token)

    def fetch_feed(
        self,
        *,
        profile: dict | None = None,
        diagnostics: dict | None = None,
    ) -> list[dict]:
        candidates = []
        self.inactive_uuids = []
        diagnostic_keys = (
            "items",
            "active",
            "inactive",
            "role_rejected",
            "location_rejected",
            "returned",
        )
        if diagnostics is not None:
            diagnostics.update({key: 0 for key in diagnostic_keys})
            diagnostics["role_rejected_titles"] = []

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
                    if diagnostics is not None:
                        diagnostics["items"] += 1
                        diagnostics["inactive"] += 1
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

            page_diagnostics = {} if diagnostics is not None else None
            normalized_candidates = self.normalize_feed(
                normalized_payload,
                profile=profile,
                diagnostics=page_diagnostics,
            )
            candidates.extend(normalized_candidates)

            if diagnostics is not None and page_diagnostics is not None:
                for key in diagnostic_keys:
                    diagnostics[key] += page_diagnostics[key]
                diagnostics["role_rejected_titles"].extend(
                    page_diagnostics["role_rejected_titles"]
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
        diagnostics: dict | None = None,
    ) -> list[dict]:
        candidates = []
        items_count = 0
        active_count = 0
        inactive_count = 0
        role_rejected = 0
        role_rejected_titles = []
        location_rejected = 0

        for item in feed_payload.get("items", []):
            items_count += 1
            feed_entry = item.get("_feed_entry", {})

            if feed_entry.get("status") != "ACTIVE":
                inactive_count += 1
                continue

            active_count += 1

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
                role_matches = any(
                    role in title
                    or role.replace(" ", "").replace("-", "")
                    in title.replace(" ", "").replace("-", "")
                    for role in (
                        *preferred_roles,
                        *ENGLISH_ROLE_TERMS,
                    )
                    if role
                )
                location_decision, _ = geography_decision(
                    {"location": location},
                    profile.get("max_commute_minutes", 65),
                )
                excluded_locations = [
                    str(excluded).casefold()
                    for excluded in profile.get("excluded_locations", [])
                ]
                location_excluded = (
                    location_decision["status"] == "excluded"
                    or location in excluded_locations
                )

                if not role_matches:
                    role_rejected += 1
                    role_rejected_titles.append(
                        str(
                            feed_entry.get("title")
                            or item.get("title")
                            or ""
                        )
                    )
                    continue

                if location_excluded:
                    location_rejected += 1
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

        if diagnostics is not None:
            diagnostics.update(
                {
                    "items": items_count,
                    "active": active_count,
                    "inactive": inactive_count,
                    "role_rejected": role_rejected,
                    "role_rejected_titles": role_rejected_titles,
                    "location_rejected": location_rejected,
                    "returned": len(candidates),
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
