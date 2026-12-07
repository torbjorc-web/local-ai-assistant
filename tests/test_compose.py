from pathlib import Path


def test_job_database_mount_is_writable():
    compose = Path("compose.yaml").read_text(
        encoding="utf-8"
    )

    read_only_mount = (
        "C:/Users/torbj/jobs.db:/job-agent/jobs.db:ro"
    )
    writable_mount = (
        "C:/Users/torbj/jobs.db:/job-agent/jobs.db"
    )

    assert read_only_mount not in compose
    assert writable_mount in compose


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
            "C:/Users/torbj/OneDrive/"
            "Torbjorn_Carlsen_CV ny.docx:"
            "/job-agent/candidate.docx:ro"
        ),
    ]

    for mount in read_only_mounts:
        assert mount in compose
