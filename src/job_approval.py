"""Persistent proposal queue for job registrations.

This is an internal storage component, not an authorization boundary.
Callers must authenticate users and require explicit approval before writes.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from pathlib import Path
from uuid import uuid4


CONFIRMATION_TOKEN_TTL_SECONDS = 300
_SAFE_JOURNAL_MODES = frozenset({"delete", "truncate", "persist"})


class InvalidJobApprovalConfirmation(ValueError):
    pass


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
            con.execute("""
                CREATE TABLE IF NOT EXISTS confirmations (
                    token_hash TEXT PRIMARY KEY,
                    proposal_id TEXT NOT NULL,
                    session_hash TEXT NOT NULL,
                    action TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
            """)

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

        proposal_id = f"F-{uuid4().hex}"

        with sqlite3.connect(self.queue_path) as con:
            con.execute(
                """
                INSERT INTO proposals
                    (proposal_id, position, company_name, location, job_url)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    proposal_id,
                    position.strip(),
                    company_name.strip(),
                    location.strip() if location is not None else None,
                    job_url.strip(),
                ),
            )

        return self.get_proposal(proposal_id)

    def get_proposal(self, proposal_id: str) -> dict | None:
        with sqlite3.connect(self.queue_path) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
        return dict(row) if row else None

    def find_existing(self, job_url: str) -> dict | None:
        with sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True) as con:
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
    ) -> str:
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()
        expires_at = time.time() + CONFIRMATION_TOKEN_TTL_SECONDS

        with sqlite3.connect(self.queue_path, timeout=15) as con:
            con.execute("BEGIN IMMEDIATE")
            proposal = con.execute(
                """
                SELECT status
                FROM proposals
                WHERE proposal_id = ?
                """,
                (proposal_id,),
            ).fetchone()
            if proposal is None:
                raise ValueError("proposal not found")
            if proposal[0] != "pending":
                raise ValueError("proposal already approved")

            con.execute(
                """
                INSERT INTO confirmations (
                    token_hash,
                    proposal_id,
                    session_hash,
                    action,
                    expires_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    proposal_id,
                    session_hash,
                    action,
                    expires_at,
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
                    SELECT proposal_id, session_hash, action, expires_at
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
        with sqlite3.connect(self.db_path, timeout=15) as con:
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
            SET status = 'approved', job_id = ?
            WHERE proposal_id = ? AND status = 'pending'
            """,
            (job_id, proposal_id),
        )
        return {
            "proposal_id": proposal_id,
            "job_id": job_id,
            "status": "approved",
        }
