import hashlib
import json
import logging
import math
import re
import time
from dataclasses import dataclass, asdict, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TRIP_URL = "https://api.entur.io/journey-planner/v3/graphql"
PLACE_URL = "https://api.entur.io/geocoder/v3/place"
DESTINATION_STOP_PATTERN = re.compile(r"^NSR:StopPlace:\d+$")
GEOCODER_URL = "https://api.entur.io/geocoder/v3/autocomplete"
TIMEZONE = ZoneInfo("Europe/Oslo")

CLIENT_NAME_PATTERN = re.compile(r"^[a-z0-9]+-[a-z0-9-]+$")
STOP_ID_PATTERN = re.compile(r"^NSR:(StopPlace|Quay):\d+$")

TRIP_QUERY = """
query($from: String!, $lat: Float!, $lon: Float!, $dateTime: DateTime!) {
  trip(
    from: {place: $from}
    to: {coordinates: {latitude: $lat, longitude: $lon}}
    dateTime: $dateTime
    arriveBy: true
    numTripPatterns: 8
  ) {
    tripPatterns {
      duration
      expectedEndTime
      legs { mode duration }
    }
  }
}
"""

CACHEABLE_STATUSES = {
    "ok",
    "no_journey",
    "excessive_walking",
    "excessive_transfers",
    "geocoding_failed",
    "ambiguous_destination",
    "invalid_destination_stop",
    "destination_stop_not_found",
    "door_to_door_unknown",
}

MAX_GEOCODE_CANDIDATES = 5
SAME_PLACE_KM = 2.0
COMPOUND_DESTINATION = re.compile(r"[/;]|\s(og|eller|and|or)\s", re.IGNORECASE)


@dataclass(frozen=True)
class CommuteResult:
    status: str
    reason: str
    commute_minutes: int | None = None
    walk_minutes: int | None = None
    transfers: int | None = None
    stop_to_destination_minutes: int | None = None
    origin_label: str | None = None
    arrival_time: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def unknown_result(status: str, reason: str) -> CommuteResult:
    return CommuteResult(status=status, reason=reason)


class CommuteProvider(Protocol):
    def lookup(
        self,
        destination: str | None,
        today: date | None = None,
    ) -> CommuteResult: ...


class TransportError(Exception):
    pass


class TransportTimeout(TransportError):
    pass


def httpx_transport(method, url, headers, params=None, json_body=None, timeout=10.0):
    import httpx

    try:
        response = httpx.request(
            method,
            url,
            headers=headers,
            params=params,
            json=json_body,
            timeout=timeout,
        )
    except httpx.TimeoutException as error:
        raise TransportTimeout() from error
    except httpx.HTTPError as error:
        raise TransportError() from error

    try:
        body = response.json()
    except ValueError:
        body = None

    return response.status_code, dict(response.headers), body


def next_arrival_deadline(
    today: date,
    arrival_hour: int = 8,
) -> datetime:
    day = today + timedelta(days=1)

    while day.weekday() >= 5:
        day += timedelta(days=1)

    return datetime(
        day.year,
        day.month,
        day.day,
        arrival_hour,
        0,
        tzinfo=TIMEZONE,
    )


class EnturCommuteProvider:
    def __init__(
        self,
        origin_stop_id: str,
        client_name: str,
        transport: Callable = httpx_transport,
        cache_path=None,
        max_walk_minutes: int = 15,
        max_transfers: int = 2,
        max_attempts: int = 3,
        home_access_minutes: int | None = None,
        label: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not STOP_ID_PATTERN.match(origin_stop_id or ""):
            raise ValueError("invalid origin stop id")

        if not CLIENT_NAME_PATTERN.match(client_name or ""):
            raise ValueError(
                "client name must be <company>-<application>, lowercase"
            )

        self._origin = origin_stop_id
        self._headers = {"ET-Client-Name": client_name}
        self._transport = transport
        self._max_walk = max_walk_minutes
        self._max_transfers = max_transfers
        self._max_attempts = max_attempts
        self._home_access = home_access_minutes
        self._label = label
        self._fingerprint = hashlib.sha256(
            f"{origin_stop_id}|{max_walk_minutes}|{max_transfers}|"
            f"{home_access_minutes}".encode()
        ).hexdigest()[:16]
        self._sleep = sleep
        self._cache_path = Path(cache_path) if cache_path else None
        self._cache = self._load_cache()

    def lookup(self, destination, today=None) -> CommuteResult:
        if not isinstance(destination, str) or not destination.strip():
            return unknown_result(
                "no_destination", "job location is missing"
            )

        destination = destination.strip()

        if destination.upper().startswith("NSR:") and not (
            DESTINATION_STOP_PATTERN.match(destination)
        ):
            return unknown_result(
                "invalid_destination_stop",
                "destination must be an NSR:StopPlace identifier",
            )

        if COMPOUND_DESTINATION.search(destination):
            return unknown_result(
                "ambiguous_destination",
                "job location lists several places",
            )

        today = today or datetime.now(TIMEZONE).date()
        deadline = next_arrival_deadline(today)
        key = (
            f"{self._fingerprint}|{destination.strip().lower()}|"
            f"{deadline.isoformat()}"
        )

        cached = self._cache.get(key)

        if cached is not None:
            return replace(CommuteResult(**cached), origin_label=self._label)

        result = self._lookup_uncached(destination.strip(), deadline)
        result = replace(result, origin_label=self._label)

        if result.status in CACHEABLE_STATUSES:
            self._cache[key] = result.to_dict()
            self._save_cache()

        logger.info("commute lookup status=%s", result.status)
        return result

    def _lookup_uncached(self, destination, deadline) -> CommuteResult:
        if DESTINATION_STOP_PATTERN.match(destination):
            failure, coordinates = self._verify_stop(destination)
        else:
            failure, coordinates = self._geocode(destination)

        if failure is not None:
            return failure

        failure, body = self._request(
            "POST",
            TRIP_URL,
            json_body={
                "query": TRIP_QUERY,
                "variables": {
                    "from": self._origin,
                    "lat": coordinates[0],
                    "lon": coordinates[1],
                    "dateTime": deadline.isoformat(),
                },
            },
        )

        if failure is not None:
            return failure

        try:
            patterns = body["data"]["trip"]["tripPatterns"]
        except (KeyError, TypeError):
            return unknown_result(
                "error", "unexpected journey planner response"
            )

        return self._select_journey(patterns, deadline)

    def _verify_stop(self, stop_id):
        failure, body = self._request(
            "GET", PLACE_URL, params={"ids": stop_id}
        )

        if failure is not None:
            return failure, None

        try:
            feature = body["features"][0]

            if feature["properties"]["id"] != stop_id:
                raise ValueError

            lon, lat = feature["geometry"]["coordinates"][:2]
            return None, (float(lat), float(lon))
        except (KeyError, IndexError, TypeError, ValueError):
            return (
                unknown_result(
                    "destination_stop_not_found",
                    "destination stop could not be verified",
                ),
                None,
            )

    def _geocode(self, destination):
        failure, body = self._request(
            "GET",
            GEOCODER_URL,
            params={"q": destination, "limit": MAX_GEOCODE_CANDIDATES},
        )

        if failure is not None:
            return failure, None

        try:
            points = [
                (
                    float(feature["geometry"]["coordinates"][1]),
                    float(feature["geometry"]["coordinates"][0]),
                )
                for feature in body["features"]
            ]
            first = points[0]
        except (KeyError, IndexError, TypeError, ValueError):
            return (
                unknown_result(
                    "geocoding_failed",
                    "destination could not be geocoded",
                ),
                None,
            )

        if any(
            _distance_km(first, point) > SAME_PLACE_KM
            for point in points[1:]
        ):
            return (
                unknown_result(
                    "ambiguous_destination",
                    "destination matches several distant places",
                ),
                None,
            )

        return None, first

    def _select_journey(self, patterns, deadline) -> CommuteResult:
        if not isinstance(patterns, list) or not patterns:
            return unknown_result("no_journey", "no journeys available")

        valid = []
        too_much_walking = False
        too_many_transfers = False

        for pattern in patterns:
            try:
                end = datetime.fromisoformat(pattern["expectedEndTime"])
                legs = pattern["legs"]
                duration = int(pattern["duration"])
            except (KeyError, TypeError, ValueError):
                continue

            if end > deadline:
                continue

            walk = sum(
                int(leg.get("duration") or 0)
                for leg in legs
                if leg.get("mode") == "foot"
            )
            transit = [
                leg for leg in legs if leg.get("mode") != "foot"
            ]
            transfers = max(len(transit) - 1, 0)
            walk_minutes = math.ceil(walk / 60)

            if walk_minutes + (self._home_access or 0) > self._max_walk:
                too_much_walking = True
                continue

            if transfers > self._max_transfers:
                too_many_transfers = True
                continue

            valid.append(
                (duration, walk_minutes, transfers, end)
            )

        if not valid:
            if too_much_walking:
                return unknown_result(
                    "excessive_walking",
                    "all journeys exceed the walking limit",
                )

            if too_many_transfers:
                return unknown_result(
                    "excessive_transfers",
                    "all journeys exceed the transfer limit",
                )

            return unknown_result(
                "no_journey", "no journey arrives before the deadline"
            )

        duration, walk_minutes, transfers, end = min(valid)
        arrival = end.astimezone(TIMEZONE).strftime("%H:%M")

        stop_minutes = math.ceil(duration / 60)

        if self._home_access is None:
            return CommuteResult(
                status="door_to_door_unknown",
                reason="time from home to origin stop is not configured",
                walk_minutes=walk_minutes,
                transfers=transfers,
                stop_to_destination_minutes=stop_minutes,
                arrival_time=arrival,
            )

        return CommuteResult(
            status="ok",
            reason="verified journey including home access",
            commute_minutes=stop_minutes + self._home_access,
            walk_minutes=walk_minutes + self._home_access,
            transfers=transfers,
            stop_to_destination_minutes=stop_minutes,
            arrival_time=arrival,
        )

    def _request(self, method, url, params=None, json_body=None):
        for attempt in range(1, self._max_attempts + 1):
            try:
                status, headers, body = self._transport(
                    method,
                    url,
                    self._headers,
                    params=params,
                    json_body=json_body,
                    timeout=10.0,
                )
            except TransportTimeout:
                if attempt == self._max_attempts:
                    return unknown_result("timeout", "request timed out"), None

                self._sleep(2 ** (attempt - 1))
                continue
            except TransportError:
                return unknown_result("error", "request failed"), None

            lowered = {k.lower(): v for k, v in headers.items()}

            if status == 429:
                spike = "spike-allowed" in lowered

                if not spike or attempt == self._max_attempts:
                    return (
                        unknown_result("rate_limited", "rate limited"),
                        None,
                    )

                self._sleep(_retry_delay(lowered, attempt))
                continue

            if status >= 500:
                if attempt == self._max_attempts:
                    return unknown_result("error", "service error"), None

                self._sleep(2 ** (attempt - 1))
                continue

            if status != 200 or not isinstance(body, dict):
                return unknown_result("error", "unexpected response"), None

            return None, body

        return unknown_result("error", "request failed"), None

    def _load_cache(self) -> dict:
        if self._cache_path and self._cache_path.exists():
            try:
                data = json.loads(
                    self._cache_path.read_text(encoding="utf-8")
                )
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass

        return {}

    def _save_cache(self) -> None:
        if self._cache_path is None:
            return

        try:
            self._cache_path.write_text(
                json.dumps(self._cache),
                encoding="utf-8",
            )
        except OSError:
            logger.warning("commute cache could not be written")


def _distance_km(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(h))


def _retry_delay(headers: dict, attempt: int) -> float:
    try:
        return min(float(headers["retry-after"]), 30.0)
    except (KeyError, ValueError):
        return float(2 ** (attempt - 1))


WALKING_STATUSES = ("excessive_walking",)


class MultiOriginCommuteProvider:
    def __init__(self, providers):
        self._providers = list(providers)

    def lookup(self, destination, today=None) -> CommuteResult:
        results = [
            provider.lookup(destination, today=today)
            for provider in self._providers
        ]

        if not results:
            return unknown_result("error", "no origins configured")

        notes = "; ".join(
            f"{result.origin_label}: {result.status}"
            for result in results
            if result.status != "ok"
        )
        valid = [r for r in results if r.status == "ok"]

        if valid:
            best = min(valid, key=lambda r: r.commute_minutes)
            reason = best.reason

            if notes:
                reason = f"{reason}; excluded: {notes}"

            return replace(best, reason=reason)

        for status in WALKING_STATUSES:
            walking = [r for r in results if r.status == status]

            if walking:
                return unknown_result(
                    status,
                    f"no origin has a valid journey; {notes}",
                )

        first = results[0]
        return unknown_result(first.status, f"{first.reason}; {notes}")


def _parse_origins(value: str) -> list[tuple[str, str, int]]:
    origins = []

    for entry in value.split(","):
        label, separator, rest = entry.partition("=")
        stop_id, at, access = rest.partition("@")

        if not (separator and at and label.strip()):
            raise ValueError("origin must be label=stop_id@minutes")

        if not STOP_ID_PATTERN.match(stop_id.strip()):
            raise ValueError("invalid origin stop id")

        try:
            minutes = int(access)
        except ValueError as error:
            raise ValueError("home access must be whole minutes") from error

        if minutes < 0:
            raise ValueError("home access must not be negative")

        origins.append((label.strip(), stop_id.strip(), minutes))

    return origins


def commute_provider_from_env(env, **kwargs):
    client_name = env.get("ENTUR_CLIENT_NAME")
    cache_path = env.get("JOB_AGENT_COMMUTE_CACHE_PATH")
    origins = env.get("JOB_AGENT_COMMUTE_ORIGINS")

    if origins and client_name:
        return MultiOriginCommuteProvider(
            EnturCommuteProvider(
                stop_id,
                client_name,
                cache_path=cache_path,
                home_access_minutes=minutes,
                label=label,
                **kwargs,
            )
            for label, stop_id, minutes in _parse_origins(origins)
        )

    stop_id = env.get("JOB_AGENT_HOME_STOP_ID")

    if not stop_id or not client_name:
        return None

    access = env.get("JOB_AGENT_HOME_ACCESS_MINUTES")

    return EnturCommuteProvider(
        stop_id,
        client_name,
        cache_path=cache_path,
        home_access_minutes=int(access) if access else None,
        **kwargs,
    )