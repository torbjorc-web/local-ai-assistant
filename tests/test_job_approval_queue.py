import hashlib
import sqlite3

import pytest

from src.job_approval import (
    InvalidJobApprovalConfirmation,
    JobApprovalQueue,
)

ACTION = "approve_job_proposal"
SESSION = "test-session"


def _jobs_db(tmp_path, name="jobs.db"):
    path = tmp_path / name
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, "
            "Position TEXT NOT NULL, CompanyName TEXT NOT NULL, "
            "Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
        connection.executemany(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL, Notes) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (1, "Eksisterende", "Gammel AS", "https://example.test/1", "n1"),
                (2, "Systemforvalter", "Lindum", "https://example.test/2", "n2"),
            ],
        )
    connection.close()
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows(path):
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT * FROM jobs ORDER BY JobID").fetchall()
    connection.close()
    return rows


def _queue(tmp_path, db_path=None):
    return JobApprovalQueue(
        db_path=db_path or _jobs_db(tmp_path),
        queue_path=tmp_path / "approvals.db",
    )


def _approve(queue, proposal_id, **extra):
    token = queue.issue_confirmation_token(
        proposal_id=proposal_id, session_hash=SESSION, action=ACTION, **extra
    )
    return token


def _finish(queue, proposal_id, token):
    return queue.approve_with_confirmation(
        proposal_id=proposal_id,
        confirmation_token=token,
        session_hash=SESSION,
        action=ACTION,
    )


CANDIDATE = {
    "position": "Utvikler",
    "company_name": "Ny AS",
    "job_url": "https://example.test/new",
}


def test_proposals_persist_across_queue_instances(tmp_path):
    db_path = _jobs_db(tmp_path)
    first = _queue(tmp_path, db_path).propose(dict(CANDIDATE))

    reopened = _queue(tmp_path, db_path).get_proposal(first["proposal_id"])

    assert reopened["proposal_id"] == first["proposal_id"]
    assert reopened["status"] == "pending"
    assert reopened["position"] == "Utvikler"
    assert reopened["action"] == "register_job"
    assert reopened["created_at"]


def test_duplicate_pending_proposal_returns_existing_proposal(tmp_path):
    queue = _queue(tmp_path)

    first = queue.propose(dict(CANDIDATE))
    second = queue.propose(dict(CANDIDATE))

    assert second["proposal_id"] == first["proposal_id"]
    with sqlite3.connect(tmp_path / "approvals.db") as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM proposals"
        ).fetchone()[0] == 1
    connection.close()


def test_corrupted_queue_storage_is_rejected_and_left_untouched(tmp_path):
    from src.job_approval import JobApprovalStorageError

    corrupt = tmp_path / "approvals.db"
    corrupt.write_bytes(b"this is not a sqlite database" * 50)
    before = corrupt.read_bytes()

    with pytest.raises(JobApprovalStorageError):
        JobApprovalQueue(db_path=_jobs_db(tmp_path), queue_path=corrupt)

    assert corrupt.read_bytes() == before


def test_proposal_creation_never_modifies_jobs_db(tmp_path):
    db_path = _jobs_db(tmp_path)
    before = _sha(db_path)
    queue = _queue(tmp_path, db_path)

    queue.propose(dict(CANDIDATE))
    queue.propose_mark_applied(2)

    assert _sha(db_path) == before


def test_internal_approval_does_not_create_missing_jobs_database(tmp_path):
    db_path = tmp_path / "missing-jobs.db"
    queue = JobApprovalQueue(db_path=db_path, queue_path=tmp_path / "approvals.db")
    proposal = queue.propose(dict(CANDIDATE))

    with pytest.raises((sqlite3.OperationalError, InvalidJobApprovalConfirmation)):
        queue.approve(proposal_id=proposal["proposal_id"])

    assert not db_path.exists()
    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_confirmed_approval_does_not_create_missing_jobs_database(tmp_path):
    db_path = tmp_path / "missing-jobs.db"
    queue = JobApprovalQueue(db_path=db_path, queue_path=tmp_path / "approvals.db")
    proposal = queue.propose(dict(CANDIDATE))

    with pytest.raises(InvalidJobApprovalConfirmation):
        queue.approve_with_confirmation(
            proposal_id=proposal["proposal_id"], confirmation_token="synthetic",
            session_hash=SESSION, action=ACTION,
        )

    assert not db_path.exists()
    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_internal_approval_writes_to_database_with_uri_special_characters(tmp_path):
    directory = tmp_path / "synthetic #1"
    directory.mkdir()
    db_path = _jobs_db(directory)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose(dict(CANDIDATE))

    result = queue.approve(proposal_id=proposal["proposal_id"])

    assert result["status"] == "approved"
    assert result["job_id"] == 3
    assert len(_rows(db_path)) == 3
    assert not (tmp_path / "synthetic ").exists()


def test_modified_proposal_payload_is_rejected_after_confirmation(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose(dict(CANDIDATE))
    token = _approve(queue, proposal["proposal_id"])

    with sqlite3.connect(tmp_path / "approvals.db") as connection:
        connection.execute(
            "UPDATE proposals SET position = 'Noe annet' WHERE proposal_id = ?",
            (proposal["proposal_id"],),
        )
    connection.close()

    with pytest.raises(InvalidJobApprovalConfirmation):
        _finish(queue, proposal["proposal_id"], token)

    assert len(_rows(db_path)) == 2
    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_tampered_proposal_cannot_receive_confirmation(tmp_path):
    queue = _queue(tmp_path)
    proposal = queue.propose(dict(CANDIDATE))
    with sqlite3.connect(tmp_path / "approvals.db") as connection:
        connection.execute(
            "UPDATE proposals SET company_name = 'Angriper' WHERE proposal_id = ?",
            (proposal["proposal_id"],),
        )
    connection.close()

    with pytest.raises(ValueError, match="modified"):
        _approve(queue, proposal["proposal_id"])


def test_mark_applied_updates_only_the_approved_job(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    before = _rows(db_path)
    proposal = queue.propose_mark_applied(2)

    assert proposal["action"] == "mark_applied"
    assert proposal["target_job_id"] == 2
    assert _rows(db_path) == before

    token = _approve(queue, proposal["proposal_id"])
    result = _finish(queue, proposal["proposal_id"], token)

    after = _rows(db_path)
    assert result["status"] == "approved"
    assert result["job_id"] == 2
    assert after[0] == before[0]
    assert after[1][:6] == before[1][:6]
    assert after[1][6] == 1
    assert after[1][7] == "Søkt"
    assert after[1][8]
    assert after[1][9:] == before[1][9:]
    assert [row[0] for row in after] == [1, 2]


def test_mark_applied_rejects_nonexistent_or_already_applied_job(tmp_path):
    db_path = _jobs_db(tmp_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "UPDATE jobs SET Applied = 1, Status = 'Søkt' WHERE JobID = 1"
        )
    connection.close()
    queue = _queue(tmp_path, db_path)

    with pytest.raises(ValueError, match="not found"):
        queue.propose_mark_applied(99)
    with pytest.raises(ValueError, match="already applied"):
        queue.propose_mark_applied(1)
    with pytest.raises(ValueError):
        queue.propose_mark_applied(True)


def test_mark_applied_confirmation_cannot_be_reused(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose_mark_applied(2)
    token = _approve(queue, proposal["proposal_id"])
    _finish(queue, proposal["proposal_id"], token)
    after_first = _rows(db_path)

    with pytest.raises(InvalidJobApprovalConfirmation):
        _finish(queue, proposal["proposal_id"], token)

    assert _rows(db_path) == after_first


def test_mark_applied_for_deleted_job_rolls_back(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose_mark_applied(2)
    token = _approve(queue, proposal["proposal_id"])
    with sqlite3.connect(db_path) as connection:
        connection.execute("DELETE FROM jobs WHERE JobID = 2")
    connection.close()
    before = _rows(db_path)

    with pytest.raises(ValueError, match="not found"):
        _finish(queue, proposal["proposal_id"], token)

    assert _rows(db_path) == before
    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_failed_registration_rolls_back_and_keeps_job_ids(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose(
        {**CANDIDATE, "job_url": "https://example.test/1"}
    )
    token = _approve(queue, proposal["proposal_id"])
    before = _rows(db_path)

    with pytest.raises(ValueError, match="already exists"):
        _finish(queue, proposal["proposal_id"], token)

    assert _rows(db_path) == before
    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_executed_proposal_cannot_be_executed_again(tmp_path):
    db_path = _jobs_db(tmp_path)
    queue = _queue(tmp_path, db_path)
    proposal = queue.propose(dict(CANDIDATE))
    _finish(queue, proposal["proposal_id"], _approve(queue, proposal["proposal_id"]))

    with pytest.raises(ValueError, match="already approved"):
        _approve(queue, proposal["proposal_id"])

    assert len(_rows(db_path)) == 3
    executed = queue.get_proposal(proposal["proposal_id"])
    assert executed["status"] == "approved"
    assert executed["job_id"] == 3
    assert executed["approved_at"]


def test_possible_repost_requires_additional_confirmation(tmp_path):
    queue = _queue(tmp_path)
    proposal = queue.propose(
        {**CANDIDATE, "requires_additional_confirmation": True}
    )

    with pytest.raises(ValueError, match="additional confirmation"):
        _approve(queue, proposal["proposal_id"])

    assert _approve(
        queue, proposal["proposal_id"], repost_acknowledged=True
    )


def test_enqueue_registration_proposals_classifies_without_writing(tmp_path):
    from src.job_approval import enqueue_registration_proposals

    db_path = _jobs_db(tmp_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "UPDATE jobs SET Applied = 1, Status = 'Søkt' WHERE JobID = 1"
        )
    connection.close()
    before = _sha(db_path)
    queue = _queue(tmp_path, db_path)

    proposals = [
        {"action": "register_candidate", "position": "Utvikler",
         "company": "Ny AS", "url": "https://example.test/new",
         "requires_approval": True},
        {"action": "register_candidate", "position": "Eksisterende",
         "company": "Gammel AS", "url": "https://example.test/1",
         "requires_approval": True},
        {"action": "register_candidate", "position": "Systemforvalter",
         "company": "Lindum", "url": "https://example.test/other-url",
         "requires_approval": True},
        {"action": "register_candidate", "position": None,
         "company": "Ukjent AS", "url": "https://example.test/x",
         "requires_approval": True},
    ]

    outcome = enqueue_registration_proposals(
        proposals, queue=queue, db_path=db_path
    )
    again = enqueue_registration_proposals(
        proposals, queue=queue, db_path=db_path
    )

    enqueued = {item["position"]: item for item in outcome["enqueued"]}
    assert set(enqueued) == {"Utvikler", "Systemforvalter"}
    assert enqueued["Utvikler"]["proposal_id"].startswith("F-")
    assert enqueued["Utvikler"]["status"] == "pending"
    assert enqueued["Utvikler"]["requires_approval"] is True
    assert enqueued["Utvikler"]["requires_additional_confirmation"] is False
    assert enqueued["Systemforvalter"]["requires_additional_confirmation"] is True
    reasons = {item["position"]: item["skip_reason"] for item in outcome["skipped"]}
    assert reasons["Eksisterende"] == "already_applied"
    assert reasons[None] == "incomplete"
    assert {i["proposal_id"] for i in again["enqueued"]} == {
        i["proposal_id"] for i in outcome["enqueued"]
    }
    assert _sha(db_path) == before


def test_create_job_approval_queue_uses_configured_path(tmp_path):
    from src.job_approval import create_job_approval_queue

    db_path = _jobs_db(tmp_path)
    configured = tmp_path / "data" / "approvals.db"
    configured.parent.mkdir()

    queue = create_job_approval_queue(
        db_path, env={"JOB_APPROVAL_DB_PATH": str(configured)}
    )

    assert queue.queue_path == configured
    assert configured.exists()
    assert create_job_approval_queue(db_path, env={}) is None


def test_runner_enqueues_proposals_only_outside_dry_run(tmp_path):
    import asyncio

    from src.job_agent_startup_runner import DailyJobStartupRunner

    class Runtime:
        db_path = _jobs_db(tmp_path)
        search_service = object()
        page_reader = object()

        async def readiness(self):
            return {"ready": True}

    async def workflow(**kwargs):
        return {
            "registration_proposals": [
                {"action": "register_candidate", "position": "Utvikler",
                 "company": "Ny AS", "url": "https://example.test/new",
                 "requires_approval": True}
            ]
        }

    def run(dry_run):
        queue = _queue(tmp_path, Runtime.db_path)
        runner = DailyJobStartupRunner(
            runtime=Runtime(),
            workflow_func=workflow,
            dry_run=dry_run,
            proposal_queue=queue,
        )
        return queue, asyncio.run(runner.run())

    before = _sha(Runtime.db_path)
    queue, dry = run(True)
    assert "proposal_id" not in dry["registration_proposals"][0]
    with sqlite3.connect(tmp_path / "approvals.db") as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM proposals"
        ).fetchone()[0] == 0
    connection.close()

    queue, normal = run(False)
    item = normal["registration_proposals"][0]
    assert queue.get_proposal(item["proposal_id"])["status"] == "pending"
    assert _sha(Runtime.db_path) == before


def test_report_shows_proposal_id_and_repost_warning():
    from src.job_agent import format_daily_job_recommendations

    report = format_daily_job_recommendations(
        [],
        registration_proposals=[
            {
                "action": "register_candidate",
                "position": "Systemforvalter",
                "company": "Lindum",
                "url": "https://example.test/x",
                "requires_approval": True,
                "proposal_id": "F-abc123",
                "requires_additional_confirmation": True,
            }
        ],
    )

    assert "Forslag-ID: F-abc123" in report
    assert "Mulig gjenutlysning" in report


def _api_session(monkeypatch):
    from src import auth

    session = "fake-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {auth._session_key(session): ("user", auth._now() + 3600)},
    )
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")
    return session, auth._session_key(session)


def test_api_uses_configured_queue_path_and_requires_repost_acknowledgement(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from src.api import app

    db_path = _jobs_db(tmp_path)
    configured = tmp_path / "approvals.db"
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))
    monkeypatch.setenv("JOB_APPROVAL_DB_PATH", str(configured))
    monkeypatch.setattr(app.state, "job_approval_queue", None, raising=False)
    session, _ = _api_session(monkeypatch)

    proposal = JobApprovalQueue(
        db_path=db_path, queue_path=configured
    ).propose({**CANDIDATE, "requires_additional_confirmation": True})

    client = TestClient(app)
    client.cookies.set("session", session)
    headers = {"X-Job-Approval-Key": "test-api-key"}
    url = f"/job-approvals/{proposal['proposal_id']}/confirmation"

    plain = client.post(url, headers=headers, json={"confirmed": True})
    acknowledged = client.post(
        url,
        headers=headers,
        json={"confirmed": True, "confirm_possible_repost": True},
    )

    assert plain.status_code == 403
    assert acknowledged.status_code == 200
    assert not (tmp_path / "job_approvals.db").exists()


def test_api_reports_unavailable_when_queue_storage_is_corrupted(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from src.api import app

    db_path = _jobs_db(tmp_path)
    corrupt = tmp_path / "approvals.db"
    corrupt.write_bytes(b"garbage" * 100)
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))
    monkeypatch.setenv("JOB_APPROVAL_DB_PATH", str(corrupt))
    monkeypatch.setattr(app.state, "job_approval_queue", None, raising=False)
    session, _ = _api_session(monkeypatch)

    client = TestClient(app)
    client.cookies.set("session", session)
    response = client.post(
        "/job-approvals/F-x/confirmation",
        headers={"X-Job-Approval-Key": "test-api-key"},
        json={"confirmed": True},
    )

    assert response.status_code == 503
    assert corrupt.read_bytes() == b"garbage" * 100
