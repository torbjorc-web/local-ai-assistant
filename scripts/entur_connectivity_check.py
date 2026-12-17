"""Read-only Entur connectivity check.

Verifies that the configured origin stops exist in the Entur stop registry
and, with --destination, runs one commute lookup per origin. Nothing is
written to jobs.db and no home address is used.

Usage:
    python scripts/entur_connectivity_check.py
    python scripts/entur_connectivity_check.py --destination "Oslo S"
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.commute import (  # noqa: E402
    EnturCommuteProvider,
    httpx_transport,
)

PLACE_URL = "https://api.entur.io/geocoder/v3/place"
CONFIG_FILE = Path(__file__).resolve().parents[1] / ".env.commute"


def load_config() -> dict:
    config = {}

    if CONFIG_FILE.exists():
        for line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                config[key.strip()] = value.strip()

    for key in (
        "ENTUR_CLIENT_NAME",
        "JOB_AGENT_HOME_STOP_ID",
        "JOB_AGENT_ALT_STOP_ID",
        "JOB_AGENT_HOME_ACCESS_MINUTES",
    ):
        if os.environ.get(key):
            config[key] = os.environ[key]

    return config


def verify_stop(stop_id: str, client_name: str) -> bool:
    status, _, body = httpx_transport(
        "GET",
        PLACE_URL,
        {"ET-Client-Name": client_name},
        params={"ids": stop_id},
    )
    features = (body or {}).get("features") or []

    if status != 200 or not features:
        print(f"{stop_id}: NOT VERIFIED (HTTP {status})")
        return False

    properties = features[0].get("properties", {})
    modes = [m.get("mode") for m in properties.get("transportModes", [])]
    print(
        f"{stop_id}: {properties.get('names', {}).get('display')} "
        f"modes={modes}"
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", default=None)
    args = parser.parse_args()

    config = load_config()
    client_name = config.get("ENTUR_CLIENT_NAME")
    stops = [
        ("preferred", config.get("JOB_AGENT_HOME_STOP_ID")),
        ("alternative", config.get("JOB_AGENT_ALT_STOP_ID")),
    ]

    if not client_name or not stops[0][1]:
        print("Missing ENTUR_CLIENT_NAME or JOB_AGENT_HOME_STOP_ID")
        return 2

    access = config.get("JOB_AGENT_HOME_ACCESS_MINUTES")
    ok = True

    for label, stop_id in stops:
        if not stop_id:
            continue

        print(f"[{label}]")
        ok = verify_stop(stop_id, client_name) and ok

        if args.destination:
            provider = EnturCommuteProvider(
                stop_id,
                client_name,
                home_access_minutes=int(access) if access else None,
            )
            print(provider.lookup(args.destination).to_dict())

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
