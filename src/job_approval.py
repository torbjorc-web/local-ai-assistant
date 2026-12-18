"""Persistent proposal queue for job registrations.

This is an internal storage component, not an authorization boundary.
Callers must authenticate users and require explicit approval before writes.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from src.services.job_database import connect_read_only


CONFIRMATION_TOKEN_TTL_SECONDS = 300
_SAFE_JOURNAL_MODES = frozenset({"delete", "truncate", "persist"})


REGISTER_ACTION = "register_job"
MARK_APPLIED_ACTION = "mark_applied"
_NEW_PROPOSAL_COLUMNS = {
    "action": "TEXT NOT NULL DEFAULT 'register_job'",
    "target_job_id": "INTEGER",
    "created_at": "TEXT",
    "approved_at": "TEXT",
    "requires_additional_confirmation": "INTEGER NOT NULL DEFAULT 0",
    "payload_hash": "TEXT",
}


class InvalidJobApprovalConfirmation(ValueError):
    pass


class JobApprovalStorageError(RuntimeError):
    """The approval queue storage is unreadable or corrupted."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _payload_hash(row) -> str:
    payload = json.dumps(
        [
            row["action"],
            row["position"],
            row["company_name"],
            row["location"],
            row["job_url"],
            row["target_job_id"],
            int(bool(row["requires_additional_confirmation"])),
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class JobApprovalQueue:
    def __init__(
        self,
        *,
        db_path: str | Path,
        queue_path: str | Path | None = None,
    ):
        self.db_path = Path(db_path)
        self.queue_path = (
            Path(queue_path)
            if queue_path is not None
            else self.db_path.with_name("job_approvals.db")
        )
        if self.db_path.resolve() == self.queue_path.resolve():
            raise ValueError("queue_path must differ from db_path")
        try:
            self._initialize_storage()
        except sqlite3.DatabaseError as error:
            raise JobApprovalStorageError(
                "Approval queue storage is unreadable or corrupted."
            ) from error

    def _initialize_storage(self) -> None:
        with sqlite3.connect(self.queue_path) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("""
                CREATE TABLE IF NOT EXISTS proposals (
                    proposal_id TEXT PRIMARY KEY,
                    position TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    location TEXT,
                    job_url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'approved')),
                    job_id INTEGER
                )
            """)
            columns = {
                row[1].lower() for row in con.execute("PRAGMA table_info(proposals)")
            }
            if "location" not in columns:
                con.execute("ALTER TABLE proposals ADD COLUMN location TEXT")
            for name, definition in _NEW_PROPOSAL_COLUMNS.items():
                if name not in columns:
                    con.execute(
                        f"ALTER TABLE proposals ADD COLUMN {name} {definition}"
                    )
            con.execute("""
                CREATE TABLE IF NOT EXISTS confirmations (
                    token_hash TEXT PRIMARY KEY,
                    proposal_id TEXT NOT NULL,
                    session_hash TEXT NOT NULL,
                    action TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
            """)
            confirmation_columns = {
                row[1].lower()
                for row in con.execute("PRAGMA table_info(confirmations)")
            }
            if "payload_hash" not in confirmation_columns:
                con.execute(
                    "ALTER TABLE confirmations ADD COLUMN payload_hash TEXT"
                )
            con.row_factory = sqlite3.Row
            for row in con.execute(
                "SELECT * FROM proposals WHERE payload_hash IS NULL"
            ).fetchall():
                con.execute(
                    "UPDATE proposals SET payload_hash = ?, "
                    "created_at = COALESCE(created_at, ?) "
                    "WHERE proposal_id = ?",
                    (_payload_hash(row), _utc_now(), row["proposal_id"]),
                )

    def propose(self, candidate: dict) -> dict:
        position = candidate["position"]
        company_name = candidate["company_name"]
        location = candidate.get("location")
        job_url = candidate["job_url"]

        if not all(
            isinstance(value, str) and value.strip()
            for value in (position, company_name, job_url)
        ):
            raise ValueError(
                "position, company_name and job_url are required"
            )
        if location is not None and not isinstance(location, str):
            raise ValueError("location must be a string or None")

        return self._insert_proposal(
            action=REGISTER_ACTION,
            position=position.strip(),
            company_name=company_name.strip(),
            location=location.strip() if location is not None else None,
            job_url=job_url.strip(),
            target_job_id=None,
            requires_additional_confirmation=bool(
                candidate.get("requires_additional_confirmation")
            ),
        )

    def propose_mark_applied(self, job_id: int) -> dict:
        if isinstance(job_id, bool) or not isinstance(job_id, int):
            raise ValueError("job_id must be an integer")
        with closing(connect_read_only(self.db_path)) as con:
            con.row_factory = sqlite3.Row
            job = con.execute(
                "SELECT JobID, Position, CompanyName, Location, JobURL, "
                "Applied, Status FROM jobs WHERE JobID = ?",
                (job_id,),
            ).fetchone()
        if job is None:
            raise ValueError("job not found")
        if job["Applied"] == 1 or str(job["Status"] or "").casefold() == "søkt":
            raise ValueError("job already applied")
        return self._insert_proposal(
            action=MARK_APPLIED_ACTION,
            position=job["Position"] or "Ukjent stilling",
            company_name=job["CompanyName"] or "Ukjent arbeidsgiver",
            location=job["Location"],
            job_url=job["JobURL"] or f"jobid:{job_id}",
            target_job_id=job_id,
            requires_additional_confirmation=False,
        )

    def _insert_proposal(self, **fields) -> dict:
        with sqlite3.connect(self.queue_path, timeout=15) as con:
            con.row_factory = sqlite3.Row
            con.execute("BEGIN IMMEDIATE")
            if fields["action"] == MARK_APPLIED_ACTION:
                duplicate = con.execute(
                    "SELECT proposal_id FROM proposals WHERE status = 'pending' "
                    "AND action = ? AND target_job_id = ?",
                    (fields["action"], fields["target_job_id"]),
                ).fetchone()
            else:
                duplicate = con.execute(
                    "SELECT proposal_id FROM proposals WHERE status = 'pending' "
                    "AND action = ? AND job_url = ?",
                    (fields["action"], fields["job_url"]),
                ).fetchone()
            if duplicate is not None:
                return self.get_proposal(duplicate["proposal_id"])

            proposal_id = f"F-{uuid4().hex}"
            con.execute(
                """
                INSERT INTO proposals
                    (proposal_id, position, company_name, location, job_url,
                     action, target_job_id, created_at,
                     requires_additional_confirmation, payload_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal_id,
                    fields["position"],
                    fields["company_name"],
                    fields["location"],
                    fields["job_url"],
                    fields["action"],
                    fields["target_job_id"],
                    _utc_now(),
                    int(fields["requires_additional_confirmation"]),
                    _payload_hash(fields),
                ),
            )

        return self.get_proposal(proposal_id)

    def get_proposal(self, proposal_id: str) -> dict | None:
        with sqlite3.connect(self.queue_path) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
        if row is None:
            return None
        proposal = dict(row)
        proposal["requires_additional_confirmation"] = bool(
            proposal["requires_additional_confirmation"]
        )
        return proposal

    def find_existing(self, job_url: str) -> dict | None:
        with closing(connect_read_only(self.db_path)) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT * FROM jobs WHERE JobURL = ? LIMIT 1", (job_url,)
            ).fetchone()
        return dict(row) if row else None

    def issue_confirmation_token(
        self,
        *,
        proposal_id: str,
        session_hash: str,
        action: str,
        repost_acknowledged: bool = False,
    ) -> str:
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()
        expires_at = time.time() + CONFIRMATION_TOKEN_TTL_SECONDS

        with sqlite3.connect(self.queue_path, timeout=15) as con:
            con.row_factory = sqlite3.Row
            con.execute("BEGIN IMMEDIATE")
            proposal = con.execute(
                """
                SELECT *
                FROM proposals
                WHERE proposal_id = ?
                """,
                (proposal_id,),
            ).fetchone()
            if proposal is None:
                raise ValueError("proposal not found")
            if proposal["status"] != "pending":
                raise ValueError("proposal already approved")
            payload_hash = _payload_hash(proposal)
            if payload_hash != proposal["payload_hash"]:
                raise ValueError("proposal data was modified")
            if (
                proposal["requires_additional_confirmation"]
                and repost_acknowledged is not True
            ):
                raise ValueError("additional confirmation required")

            con.execute(
                """
                INSERT INTO confirmations (
                    token_hash,
                    proposal_id,
                    session_hash,
                    action,
                    expires_at,
                    payload_hash
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    proposal_id,
                    session_hash,
                    action,
                    expires_at,
                    payload_hash,
                ),
            )

        return token

    def approve_with_confirmation(
        self,
        *,
        proposal_id: str,
        confirmation_token: str,
        session_hash: str,
        action: str,
    ) -> dict:
        token_hash = hashlib.sha256(
            confirmation_token.encode("utf-8")
        ).hexdigest()

        db_uri = f"{self.db_path.resolve().as_uri()}?mode=rw"
        try:
            connection = sqlite3.connect(
                db_uri,
                uri=True,
                timeout=15,
            )
        except sqlite3.OperationalError as error:
            if not self.db_path.exists():
                raise InvalidJobApprovalConfirmation(
                    "Job database is unavailable."
                ) from error
            raise

        with connection as con:
            con.row_factory = sqlite3.Row
            con.execute(
                "ATTACH DATABASE ? AS approval_queue",
                (str(self.queue_path),),
            )
            con.execute("BEGIN IMMEDIATE")
            try:
                journal_modes = []
                for schema in ("main", "approval_queue"):
                    row = con.execute(
                        f"PRAGMA {schema}.journal_mode"
                    ).fetchone()
                    journal_modes.append(
                        row[0].lower()
                        if row is not None and isinstance(row[0], str)
                        else None
                    )
                if any(
                    mode not in _SAFE_JOURNAL_MODES
                    for mode in journal_modes
                ):
                    raise InvalidJobApprovalConfirmation(
                        "Unsafe SQLite journal mode."
                    )

                confirmation = con.execute(
                    """
                    SELECT proposal_id, session_hash, action, expires_at,
                           payload_hash
                    FROM approval_queue.confirmations
                    WHERE token_hash = ?
                    """,
                    (token_hash,),
                ).fetchone()
                if (
                    confirmation is None
                    or confirmation["proposal_id"] != proposal_id
                    or not secrets.compare_digest(
                        confirmation["session_hash"],
                        session_hash,
                    )
                    or confirmation["action"] != action
                    or confirmation["expires_at"] <= time.time()
                ):
                    raise InvalidJobApprovalConfirmation(
                        "Invalid or expired confirmation."
                    )

                bound_row = con.execute(
                    "SELECT * FROM approval_queue.proposals "
                    "WHERE proposal_id = ?",
                    (proposal_id,),
                ).fetchone()
                if (
                    bound_row is not None
                    and _payload_hash(bound_row)
                    != confirmation["payload_hash"]
                ):
                    raise InvalidJobApprovalConfirmation(
                        "Proposal data was modified after confirmation."
                    )

                result = self._approve_in_transaction(
                    con,
                    proposal_id,
                )
                deleted = con.execute(
                    """
                    DELETE FROM approval_queue.confirmations
                    WHERE token_hash = ?
                    """,
                    (token_hash,),
                )
                if deleted.rowcount != 1:
                    raise InvalidJobApprovalConfirmation(
                        "Invalid or expired confirmation."
                    )
                con.commit()
            except Exception:
                con.rollback()
                raise

        return result

    def approve(self, *, proposal_id: str) -> dict:
        """Approve for trusted internal callers; HTTP callers must use confirmation."""
        # Use one SQLite connection with ATTACH for a single transaction across
        # the job table and proposal queue (ordinary rollback journal mode).
        db_uri = f"{self.db_path.resolve().as_uri()}?mode=rw"
        with sqlite3.connect(db_uri, uri=True, timeout=15) as con:
            con.row_factory = sqlite3.Row
            con.execute("ATTACH DATABASE ? AS approval_queue", (str(self.queue_path),))
            con.execute("BEGIN IMMEDIATE")
            try:
                result = self._approve_in_transaction(
                    con,
                    proposal_id,
                )
                con.commit()
            except Exception:
                con.rollback()
                raise
        return result

    @staticmethod
    def _approve_in_transaction(
        connection: sqlite3.Connection,
        proposal_id: str,
    ) -> dict:
        row = connection.execute(
            """
            SELECT *
            FROM approval_queue.proposals
            WHERE proposal_id = ?
            """,
            (proposal_id,),
        ).fetchone()
        if row is None:
            raise ValueError("proposal not found")
        if row["status"] != "pending":
            raise ValueError("proposal already approved")
        if _payload_hash(row) != row["payload_hash"]:
            raise InvalidJobApprovalConfirmation(
                "Proposal data was modified after confirmation."
            )

        if row["action"] == MARK_APPLIED_ACTION:
            job_id = row["target_job_id"]
            job = connection.execute(
                "SELECT Applied, Status FROM main.jobs WHERE JobID = ?",
                (job_id,),
            ).fetchone()
            if job is None:
                raise ValueError("job not found")
            if job["Applied"] == 1 or str(job["Status"] or "").casefold() == "søkt":
                raise ValueError("job already applied")
            connection.execute(
                """
                UPDATE main.jobs
                SET Applied = 1,
                    Status = 'Søkt',
                    DateApplied = date('now')
                WHERE JobID = ?
                """,
                (job_id,),
            )
        else:
            existing = connection.execute(
                "SELECT JobID FROM main.jobs WHERE JobURL = ? LIMIT 1",
                (row["job_url"],),
            ).fetchone()
            if existing is not None:
                raise ValueError("job already exists")

            cursor = connection.execute(
                """
                INSERT INTO main.jobs (Position, CompanyName, Location, JobURL)
                VALUES (?, ?, ?, ?)
                """,
                (
                    row["position"],
                    row["company_name"],
                    row["location"],
                    row["job_url"],
                ),
            )
            job_id = cursor.lastrowid
        connection.execute(
            """
            UPDATE approval_queue.proposals
            SET status = 'approved', job_id = ?, approved_at = ?
            WHERE proposal_id = ? AND status = 'pending'
            """,
            (job_id, _utc_now(), proposal_id),
        )
        return {
            "proposal_id": proposal_id,
            "job_id": job_id,
            "status": "approved",
        }


def create_job_approval_queue(db_path, env=None) -> JobApprovalQueue | None:
    """Build the queue at the explicit JOB_APPROVAL_DB_PATH, if configured."""
    environment = os.environ if env is None else env
    configured = (environment.get("JOB_APPROVAL_DB_PATH") or "").strip()
    if not configured:
        return None
    return JobApprovalQueue(db_path=db_path, queue_path=configured)


def enqueue_registration_proposals(
    proposals, *, queue: JobApprovalQueue, db_path
) -> dict:
    """Queue verified daily proposals as approval metadata only.

    jobs.db is only read (classification); nothing is executed.
    """
    from src.services.job_comparison import compare_job_ad_with_database

    enqueued, skipped = [], []
    for proposal in proposals or []:
        title = proposal.get("position")
        employer = proposal.get("company")
        url = proposal.get("url")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (title, employer, url)
        ):
            skipped.append({**proposal, "skip_reason": "incomplete"})
            continue
        comparison = compare_job_ad_with_database(
            db_path,
            {"url": url, "company": employer, "position": title},
        )
        status = comparison["status"]
        similar = status == "possible_repost" or (
            status == "existing"
            and comparison.get("match_type") == "company_position"
        )
        if status != "new" and not similar:
            skipped.append({**proposal, "skip_reason": status})
            continue
        stored = queue.propose(
            {
                "position": title,
                "company_name": employer,
                "job_url": url,
                "requires_additional_confirmation": similar,
            }
        )
        enqueued.append(
            {
                **proposal,
                "proposal_id": stored["proposal_id"],
                "status": stored["status"],
                "created_at": stored["created_at"],
                "requires_approval": True,
                "requires_additional_confirmation": similar,
                "existing_job_id": comparison.get("job_id")
                or comparison.get("previous_job_id"),
            }
        )
    return {"enqueued": enqueued, "skipped": skipped}
