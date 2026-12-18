from pathlib import Path

import yaml


def test_job_database_mount_is_writable():
    compose = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))
    mounts = compose["services"]["assistant"]["volumes"]

    read_only_mount = (
        "C:/Users/torbj/jobs.db:/job-agent/jobs.db:ro"
    )
    writable_mount = (
        "C:/Users/torbj/jobs.db:/job-agent/jobs.db"
    )

    assert read_only_mount not in mounts
    assert writable_mount in mounts


def test_sensitive_project_mounts_remain_read_only():
    compose = Path("compose.yaml").read_text(
        encoding="utf-8"
    )

    read_only_mounts = [
        "../timeplan:/projects/timeplan:ro",
        (
            "../lokal-booking-drammen:"
            "/projects/lokal-booking-drammen:ro"
        ),
        (
            "./Torbjorn_Carlsen_CV ny.docx:"
            "/job-agent/candidate.docx:ro"
        ),
    ]

    for mount in read_only_mounts:
        assert mount in compose
