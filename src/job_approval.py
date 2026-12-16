"""Persistent proposal queue for job registrations.

This is an internal storage component, NOT an authorization boundary.
Only a separately authenticated and explicitly approved application action
should call ``approve``. No agent tools or API routes are exposed here.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from uuid import uuid4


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

    def approve(self, *, proposal_id: str) -> dict:
        """Consume a proposal once. Caller MUST verify user authorization first."""
        # Use one SQLite connection with ATTACH for a single transaction across
        # the job table and proposal queue (ordinary rollback journal mode).
        with sqlite3.connect(self.db_path, timeout=15) as con:
            con.row_factory = sqlite3.Row
            con.execute("ATTACH DATABASE ? AS approval_queue", (str(self.queue_path),))
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute(
                    "SELECT * FROM approval_queue.proposals WHERE proposal_id = ?",
                    (proposal_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("proposal not found")
                if row["status"] != "pending":
                    raise ValueError("proposal already approved")
                existing = con.execute(
                    "SELECT JobID FROM main.jobs WHERE JobURL = ? LIMIT 1",
                    (row["job_url"],),
                ).fetchone()
                if existing is not None:
                    raise ValueError("job already exists")
                cursor = con.execute(
                    "INSERT INTO main.jobs (Position, CompanyName, Location, JobURL) "
                    "VALUES (?, ?, ?, ?)",
                    (row["position"], row["company_name"], row["location"], row["job_url"]),
                )
                job_id = cursor.lastrowid
                con.execute(
                    "UPDATE approval_queue.proposals SET status = 'approved', job_id = ? "
                    "WHERE proposal_id = ? AND status = 'pending'",
                    (job_id, proposal_id),
                )
                con.commit()
            except Exception:
                con.rollback()
                raise
        return {"proposal_id": proposal_id, "job_id": job_id, "status": "approved"}
