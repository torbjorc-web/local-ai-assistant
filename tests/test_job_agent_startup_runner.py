import pytest


def test_smtp_test_cli_avoids_discovery_database_and_delivery_state(
    monkeypatch, tmp_path
):
    from src import job_agent_startup_runner as runner

    jobs = tmp_path / "jobs.db"
    state = tmp_path / "delivery.json"
    queue = tmp_path / "approval.db"
    jobs.write_bytes(b"synthetic database")
    state.write_text("existing state", encoding="utf-8")
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(jobs))
    monkeypatch.setenv("JOB_REPORT_STATE_PATH", str(state))
    monkeypatch.setenv("JOB_APPROVAL_DB_PATH", str(queue))
    delivered = []

    async def forbidden_main(*, dry_run=False):
        pytest.fail("SMTP test must not execute job discovery")

    monkeypatch.setattr(runner, "main", forbidden_main)
    monkeypatch.setattr(
        runner, "deliver_synthetic_test_email", lambda: delivered.append(True),
        raising=False,
    )

    runner.run_cli(["--smtp-test"], output_path=tmp_path / "report.txt")

    assert delivered == [True]
    assert jobs.read_bytes() == b"synthetic database"
    assert state.read_text(encoding="utf-8") == "existing state"
    assert not queue.exists()
    assert not (tmp_path / "report.txt").exists()


def test_smtp_test_cli_rejects_recipient_override(monkeypatch):
    from src import job_agent_startup_runner as runner

    async def forbidden_main(*, dry_run=False):
        pytest.fail("Invalid SMTP test arguments must not execute discovery")

    monkeypatch.setattr(runner, "main", forbidden_main)
    monkeypatch.setattr(
        runner, "deliver_synthetic_test_email",
        lambda: pytest.fail("Invalid arguments must not send email"),
        raising=False,
    )
    with pytest.raises(SystemExit) as error:
        runner.run_cli(["--smtp-test", "--recipient", "other@example.test"])
    assert error.value.code != 0


def test_smtp_test_cli_does_not_expose_credentials_on_delivery_failure(
    monkeypatch, capsys, caplog
):
    import traceback

    from src import job_agent_startup_runner as runner

    def failed_delivery():
        raise RuntimeError("Authorization: Basic SYNTHETIC_SMTP_LOG_SECRET")

    monkeypatch.setattr(
        runner, "deliver_synthetic_test_email", failed_delivery, raising=False,
    )
    with pytest.raises(RuntimeError) as error:
        runner.run_cli(["--smtp-test"])

    output = capsys.readouterr()
    traceback_text = "".join(traceback.format_exception(error.value))
    assert "SYNTHETIC_SMTP_LOG_SECRET" not in (
        output.out + output.err + caplog.text + traceback_text
    )


def test_smtp_test_cli_reports_missing_configuration(monkeypatch):
    from src import job_agent_startup_runner as runner
    from src.job_report_delivery import JobReportEmailConfigurationError

    monkeypatch.delenv("JOB_REPORT_EMAIL_TO", raising=False)
    with pytest.raises(JobReportEmailConfigurationError, match="JOB_REPORT_EMAIL_TO"):
        runner.run_cli(["--smtp-test"])


@pytest.mark.anyio
async def test_startup_runner_waits_until_ready_before_daily_workflow():
    from src.job_agent_startup_runner import (
        DailyJobStartupRunner,
    )

    observed = {
        "readiness_calls": 0,
        "workflow_calls": 0,
    }

    class FakeRuntime:
        search_service = object()
        page_reader = object()
        db_path = "jobs.db"

        async def readiness(self):
            observed["readiness_calls"] += 1

            return {
                "ready": observed["readiness_calls"] >= 2,
                "database": True,
                "cv": True,
                "page_reader": (
                    observed["readiness_calls"] >= 2
                ),
            }

    async def fake_workflow(**kwargs):
        observed["workflow_calls"] += 1

        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    async def fake_sleep(seconds):
        observed["sleep_seconds"] = seconds

    runner = DailyJobStartupRunner(
        runtime=FakeRuntime(),
        workflow_func=fake_workflow,
        sleep_func=fake_sleep,
        retry_seconds=5,
    )

    result = await runner.run()

    assert observed["readiness_calls"] == 2
    assert observed["workflow_calls"] == 1
    assert observed["sleep_seconds"] == 5

    assert result["created_count"] == 0


@pytest.mark.anyio
async def test_startup_runner_stops_after_max_readiness_attempts():
    from src.job_agent_startup_runner import (
        DailyJobStartupRunner,
        JobAgentStartupTimeoutError,
    )

    observed = {
        "readiness_calls": 0,
        "workflow_calls": 0,
        "sleep_calls": 0,
    }

    class FakeRuntime:
        search_service = object()
        page_reader = object()
        db_path = "jobs.db"

        async def readiness(self):
            observed["readiness_calls"] += 1

            return {
                "ready": False,
                "database": True,
                "cv": True,
                "page_reader": False,
            }

    async def fake_workflow(**kwargs):
        observed["workflow_calls"] += 1
        return {}

    async def fake_sleep(seconds):
        observed["sleep_calls"] += 1

    runner = DailyJobStartupRunner(
        runtime=FakeRuntime(),
        workflow_func=fake_workflow,
        sleep_func=fake_sleep,
        retry_seconds=5,
        max_readiness_attempts=3,
    )

    with pytest.raises(
        JobAgentStartupTimeoutError,
    ):
        await runner.run()

    assert observed["readiness_calls"] == 3
    assert observed["sleep_calls"] == 2
    assert observed["workflow_calls"] == 0


@pytest.mark.anyio
async def test_startup_runner_passes_injected_today_to_daily_workflow():
    from datetime import date

    from src.job_agent_startup_runner import (
        DailyJobStartupRunner,
    )

    observed = {}

    class FakeRuntime:
        search_service = object()
        page_reader = object()
        db_path = "jobs.db"

        async def readiness(self):
            return {
                "ready": True,
                "database": True,
                "cv": True,
                "page_reader": True,
            }

    async def fake_workflow(**kwargs):
        observed.update(kwargs)

        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    expected_today = date(2026, 12, 8)

    runner = DailyJobStartupRunner(
        runtime=FakeRuntime(),
        workflow_func=fake_workflow,
        today_func=lambda: expected_today,
    )

    await runner.run()

    assert observed["today"] == expected_today


@pytest.mark.anyio
async def test_startup_runner_dry_run_disables_database_persistence():
    from src.job_agent_startup_runner import (
        DailyJobStartupRunner,
    )

    observed = {}

    class FakeRuntime:
        search_service = object()
        page_reader = object()
        db_path = "jobs.db"

        async def readiness(self):
            return {
                "ready": True,
                "database": True,
                "cv": True,
                "page_reader": True,
            }

    async def fake_workflow(**kwargs):
        observed.update(kwargs)

        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    runner = DailyJobStartupRunner(
        runtime=FakeRuntime(),
        workflow_func=fake_workflow,
        dry_run=True,
    )

    result = await runner.run()

    assert observed["persist_candidate_func"] is None
    assert result["created_count"] == 0


@pytest.mark.anyio
async def test_startup_runner_normal_run_preserves_default_persistence():
    from src.job_agent_startup_runner import (
        DailyJobStartupRunner,
    )

    observed = {}

    class FakeRuntime:
        search_service = object()
        page_reader = object()
        db_path = "jobs.db"

        async def readiness(self):
            return {
                "ready": True,
                "database": True,
                "cv": True,
                "page_reader": True,
            }

    async def fake_workflow(**kwargs):
        observed.update(kwargs)

        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    runner = DailyJobStartupRunner(
        runtime=FakeRuntime(),
        workflow_func=fake_workflow,
        dry_run=False,
    )

    await runner.run()

    assert "persist_candidate_func" not in observed


@pytest.mark.anyio
async def test_startup_main_passes_dry_run_to_runner(
    monkeypatch,
):
    import src.job_agent_startup_runner as module

    runtime = object()
    observed = {}

    class FakeRunner:
        def __init__(
            self,
            *,
            runtime,
            dry_run=False,
        ):
            observed["runtime"] = runtime
            observed["dry_run"] = dry_run

        async def run(self):
            return {
                "created_count": 0,
            }

    monkeypatch.setattr(
        module,
        "create_job_agent_runtime",
        lambda: runtime,
    )

    monkeypatch.setattr(
        module,
        "DailyJobStartupRunner",
        FakeRunner,
    )

    result = await module.main(
        dry_run=True,
    )

    assert observed["runtime"] is runtime
    assert observed["dry_run"] is True
    assert result["created_count"] == 0


@pytest.mark.anyio
async def test_startup_main_creates_runtime_and_runs_runner(
    monkeypatch,
):
    import src.job_agent_startup_runner as module

    runtime = object()
    observed = {}

    class FakeRunner:
        def __init__(
            self,
            *,
            runtime,
            dry_run=False,
        ):
            observed["runtime"] = runtime
            observed["dry_run"] = dry_run

        async def run(self):
            observed["run"] = True
            return {
                "created_count": 0,
                "duplicate_count": 0,
                "action_queue": [],
            }

    monkeypatch.setattr(
        module,
        "create_job_agent_runtime",
        lambda: runtime,
        raising=False,
    )

    monkeypatch.setattr(
        module,
        "DailyJobStartupRunner",
        FakeRunner,
    )

    result = await module.main()

    assert observed["runtime"] is runtime
    assert observed["dry_run"] is False
    assert observed["run"] is True
    assert result["created_count"] == 0


def test_cli_runs_async_main(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    observed = {}
    expected_result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        observed["dry_run"] = dry_run
        return expected_result

    def fake_asyncio_run(coro):
        observed["asyncio_run_called"] = True
        observed["coroutine"] = coro

        try:
            coro.send(None)
        except StopIteration as exc:
            return exc.value
        finally:
            coro.close()

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    monkeypatch.setattr(
        module.asyncio,
        "run",
        fake_asyncio_run,
    )

    result = module.run_cli(
        [],
        output_path=tmp_path / "summary.txt",
    )

    assert observed["asyncio_run_called"] is True
    assert observed["coroutine"] is not None
    assert observed["dry_run"] is False
    assert result == expected_result


def test_cli_parses_dry_run_flag(
    monkeypatch,
):
    import src.job_agent_startup_runner as module

    observed = {}
    expected_result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        observed["dry_run"] = dry_run
        return expected_result

    def fake_asyncio_run(coro):
        observed["asyncio_run_called"] = True

        try:
            coro.send(None)
        except StopIteration as exc:
            return exc.value
        finally:
            coro.close()

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    monkeypatch.setattr(
        module.asyncio,
        "run",
        fake_asyncio_run,
    )

    result = module.run_cli(
        ["--dry-run"],
    )

    assert observed["dry_run"] is True
    assert observed["asyncio_run_called"] is True
    assert result == expected_result


def test_cli_prints_dry_run_summary(
    monkeypatch,
    capsys,
):
    import src.job_agent_startup_runner as module

    result = {
        "action_queue": [
            {"JobID": 118},
            {"JobID": 119},
        ],
        "new_candidates": [
            {"title": "Systemforvalter"},
        ],
        "evaluated_candidates": [
            {"candidate": {"title": "Systemforvalter"}},
        ],
        "duplicate_count": 3,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is True
        return result

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli(
        ["--dry-run"],
    )

    output = capsys.readouterr().out.strip()

    assert output == (
        '{"dry_run": true, '
        '"created_count": 0, '
        '"duplicate_count": 3, '
        '"new_candidates_count": 1, '
        '"evaluated_candidates_count": 1, '
        '"action_queue_count": 2, '
        '"registration_proposals_count": 0}'
    )


def test_cli_dry_run_can_print_candidate_evaluation_details(
    monkeypatch,
    capsys,
):
    import json

    from src import job_agent_startup_runner

    candidate = {
        "title": "Systemforvalter",
        "url": "job-url",
        "source": "web",
    }

    evaluation = {
        "duplicate": False,
        "continue_evaluation": True,
        "known_weight": 50,
        "job_score": 90,
        "recommendation": None,
    }

    workflow_result = {
        "created_count": 0,
        "duplicate_count": 0,
        "new_candidates": [
            candidate,
        ],
        "evaluated_candidates": [
            {
                "candidate": candidate,
                "evaluation": evaluation,
            }
        ],
        "discovery_diagnostics": {},
        "action_queue": [],
        "recommendations": [],
    }

    async def fake_main(*, dry_run=False):
        assert dry_run is True
        return workflow_result

    monkeypatch.setattr(
        job_agent_startup_runner,
        "main",
        fake_main,
    )

    job_agent_startup_runner.run_cli(
        [
            "--dry-run",
            "--details",
        ]
    )

    output = json.loads(
        capsys.readouterr().out
    )

    assert output["dry_run"] is True
    assert output["new_candidates_count"] == 1
    assert output["evaluated_candidates_count"] == 1

    assert output["new_candidates"] == [
        candidate,
    ]

    assert output["evaluated_candidates"] == [
        {
            "candidate": candidate,
            "evaluation": evaluation,
        }
    ]


def test_cli_dry_run_details_include_same_run_discovery_diagnostics(
    monkeypatch,
    capsys,
):
    import json

    from src import job_agent_startup_runner

    candidate = {"title": "Systemforvalter", "url": "job-url"}
    evaluation = {"recommendation": None}
    discovery_diagnostics = {
        "arbeidsplassen": {"items": 1, "returned": 1},
        "web": {"returned": 0},
        "combined": {"url_duplicates": 0, "accepted": 1},
    }
    calls = []

    async def fake_main(*, dry_run=False):
        calls.append(dry_run)
        return {
            "created_count": 0,
            "duplicate_count": 0,
            "new_candidates": [candidate],
            "evaluated_candidates": [
                {"candidate": candidate, "evaluation": evaluation}
            ],
            "discovery_diagnostics": discovery_diagnostics,
            "action_queue": [],
            "recommendations": [],
        }

    monkeypatch.setattr(job_agent_startup_runner, "main", fake_main)

    job_agent_startup_runner.run_cli(["--dry-run", "--details"])

    output = json.loads(capsys.readouterr().out)
    assert calls == [True]
    assert output["new_candidates_count"] == 1
    assert output["evaluated_candidates_count"] == 1
    assert output["new_candidates"] == [candidate]
    assert output["evaluated_candidates"] == [
        {"candidate": candidate, "evaluation": evaluation}
    ]
    assert output["discovery_diagnostics"] == discovery_diagnostics


def test_cli_dry_run_details_include_web_filter_diagnostics(
    monkeypatch,
    capsys,
    tmp_path,
):
    import json
    import sqlite3
    from datetime import date
    from types import SimpleNamespace

    from src import job_agent, job_agent_startup_runner

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    calls = []

    class FakeSearchService:
        def search(self, query):
            calls.append(query)
            return [
                SimpleNamespace(
                    title="Systemforvalter",
                    url="https://www.finn.no/job/ad/123",
                    content="",
                ),
                SimpleNamespace(
                    title="Search page",
                    url="https://example.test/search",
                ),
            ]

    async def fake_evaluate(candidate, **kwargs):
        return {"continue_evaluation": False}

    async def fake_read_finn_result_page_candidates(**kwargs):
        return []

    async def fake_main(*, dry_run=False):
        assert dry_run is True
        return await job_agent.run_daily_job_workflow(
            today=date(2026, 12, 10),
            db_path=db_path,
            search_service=FakeSearchService(),
            page_reader=object(),
            read_finn_result_page_candidates_func=(
                fake_read_finn_result_page_candidates
            ),
            evaluate_candidate_func=fake_evaluate,
            persist_candidate_func=None,
            load_previous_jobs_func=lambda db_path: [],
        )

    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
    )
    monkeypatch.setattr(job_agent_startup_runner, "main", fake_main)

    job_agent_startup_runner.run_cli(["--dry-run", "--details"])

    output = json.loads(capsys.readouterr().out)
    assert calls == [
        "!duckduckgo site:finn.no/job systemforvalter Drammen",
        "systemforvalter Drammen",
    ]
    assert output["new_candidates_count"] == 1
    assert output["evaluated_candidates_count"] == 1
    assert output["discovery_diagnostics"]["web"] == {
        "search_results": 4,
        "source_url_rejected": 2,
        "source_url_rejected_samples": [
            {"title": "Search page", "url": "https://example.test/search"},
            {"title": "Search page", "url": "https://example.test/search"},
        ],
        "url_duplicates": 1,
        "database_duplicates": 0,
        "returned": 1,
    }


def test_cli_reports_usn_republication(monkeypatch, capsys, tmp_path):
    import src.job_agent_startup_runner as module

    match = {
        "previous_job_id": 66,
        "score": 85,
        "requires_confirmation": True,
        "candidate": {"url": "https://example.com/new-usn-66"},
        "job_ad": {
            "position": "Funksjonell rådgiver",
            "company": "Universitetet i Sørøst-Norge",
        },
    }

    async def fake_main(*, dry_run=False):
        assert dry_run is False
        return {
            "recommendations": [],
            "republication_matches": [match],
        }

    monkeypatch.setattr(module, "main", fake_main)
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "false")
    output_path = tmp_path / "summary.txt"

    module.run_cli([], output_path=output_path)

    output = capsys.readouterr().out
    assert "MULIG NYUTLYSNING" in output
    assert "Funksjonell rådgiver" in output
    assert "Universitetet i Sørøst-Norge" in output
    assert "JobID: 66" in output
    assert "https://example.com/new-usn-66" in output
    assert "Krever manuell gjennomgang" in output
    assert "Ingen jobber å prioritere i dag." not in output
    assert output_path.read_text(encoding="utf-8") == output.rstrip("\n")


def _body(report):
    return report.split("\n\n", 1)[1]


def test_cli_prints_daily_recommendation_summary(
    monkeypatch,
    capsys,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [
            {
                "source": "new_candidate",
                "action": "VURDER",
                "reason": (
                    "Jobbscore 78 gir anbefalingen VURDER."
                ),
                "candidate": {
                    "title": "Systemforvalter",
                    "url": "https://example.com/jobs/systemforvalter",
                },
                "evaluation": {
                    "verified": True,
                    "job_score": 78,
                    "recommendation": "VURDER",
                },
            }
        ],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is False
        return result

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli(
        [],
        output_path=tmp_path / "summary.txt",
    )

    output = capsys.readouterr().out.strip()

    assert _body(output) == (
        "KREVER VIDERE VURDERING (ikke en anbefaling om å søke)\n\n"
        "Systemforvalter – Ukjent arbeidsgiver\n"
        "Sted: ukjent\n"
        "Frist: ukjent\n"
        "Relevante dokumenterte ferdigheter: ukjent\n"
        "Mangler for endelig vurdering: ukjent\n"
        "ANNONSE:\n"
        "https://example.com/jobs/systemforvalter"
    )


def test_cli_persists_daily_recommendation_summary(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    output_path = (
        tmp_path / "nested" / "logs" / "daily-job-recommendations.txt"
    )

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [
            {
                "source": "new_candidate",
                "action": "VURDER",
                "reason": (
                    "Jobbscore 78 gir anbefalingen VURDER."
                ),
                "candidate": {
                    "title": "Systemforvalter",
                    "url": (
                        "https://example.com/jobs/"
                        "systemforvalter"
                    ),
                },
                "evaluation": {
                    "verified": True,
                    "job_score": 78,
                    "recommendation": "VURDER",
                },
            }
        ],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is False
        return result

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli(
        [],
        output_path=output_path,
    )

    assert _body(output_path.read_text(
        encoding="utf-8",
    )) == (
        "KREVER VIDERE VURDERING (ikke en anbefaling om å søke)\n\n"
        "Systemforvalter – Ukjent arbeidsgiver\n"
        "Sted: ukjent\n"
        "Frist: ukjent\n"
        "Relevante dokumenterte ferdigheter: ukjent\n"
        "Mangler for endelig vurdering: ukjent\n"
        "ANNONSE:\n"
        "https://example.com/jobs/systemforvalter"
    )


def test_cli_persists_daily_summary_to_default_path(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    monkeypatch.delenv("JOB_REPORT_OUTPUT_PATH", raising=False)
    output_path = (
        tmp_path / "nested" / "logs" / "daily-job-recommendations.txt"
    )

    monkeypatch.setattr(
        module,
        "DEFAULT_DAILY_SUMMARY_PATH",
        output_path,
    )

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [
            {
                "source": "new_candidate",
                "action": "VURDER",
                "reason": (
                    "Jobbscore 78 gir anbefalingen VURDER."
                ),
                "candidate": {
                    "title": "Systemforvalter",
                    "url": (
                        "https://example.com/jobs/"
                        "systemforvalter"
                    ),
                },
                "evaluation": {
                    "verified": True,
                    "job_score": 78,
                    "recommendation": "VURDER",
                },
            }
        ],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is False
        return result

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli([])

    assert _body(output_path.read_text(
        encoding="utf-8",
    )) == (
        "KREVER VIDERE VURDERING (ikke en anbefaling om å søke)\n\n"
        "Systemforvalter – Ukjent arbeidsgiver\n"
        "Sted: ukjent\n"
        "Frist: ukjent\n"
        "Relevante dokumenterte ferdigheter: ukjent\n"
        "Mangler for endelig vurdering: ukjent\n"
        "ANNONSE:\n"
        "https://example.com/jobs/systemforvalter"
    )


def test_cli_persists_daily_summary_to_configured_path_without_email_or_state_changes(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "false")
    monkeypatch.setenv(
        "JOB_REPORT_OUTPUT_PATH",
        str(tmp_path / "configured" / "summary.txt"),
    )
    state_path = tmp_path / "delivery-state.json"
    state_path.write_text("synthetic delivery state", encoding="utf-8")
    monkeypatch.setenv("JOB_REPORT_STATE_PATH", str(state_path))
    default_path = tmp_path / "default-summary.txt"
    monkeypatch.setattr(module, "DEFAULT_DAILY_SUMMARY_PATH", default_path)

    async def fake_main(*, dry_run=False):
        assert dry_run is False
        return {"recommendations": [], "republication_matches": []}

    monkeypatch.setattr(module, "main", fake_main)
    monkeypatch.setattr(
        module,
        "create_job_report_email_delivery",
        lambda: pytest.fail("Email delivery must remain disabled"),
    )

    module.run_cli([])

    configured_path = tmp_path / "configured" / "summary.txt"
    assert configured_path.is_file()
    assert not default_path.exists()
    assert state_path.read_text(encoding="utf-8") == "synthetic delivery state"


def test_cli_rejects_empty_configured_report_path_before_workflow(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_RUNNER_ENABLED", "true")
    monkeypatch.setenv("JOB_REPORT_OUTPUT_PATH", "")
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "false")
    state_path = tmp_path / "delivery-state.json"
    state_path.write_text("synthetic delivery state", encoding="utf-8")
    monkeypatch.setenv("JOB_REPORT_STATE_PATH", str(state_path))
    default_path = tmp_path / "default-summary.txt"
    monkeypatch.setattr(module, "DEFAULT_DAILY_SUMMARY_PATH", default_path)

    async def forbidden_main(*, dry_run=False):
        pytest.fail("Invalid report path must fail before workflow execution")

    monkeypatch.setattr(module, "main", forbidden_main)

    with pytest.raises(ValueError, match="JOB_REPORT_OUTPUT_PATH"):
        module.run_cli([])

    assert not default_path.exists()
    assert state_path.read_text(encoding="utf-8") == "synthetic delivery state"


def test_cli_dry_run_does_not_overwrite_daily_summary(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    output_path = (
        tmp_path / "daily-job-recommendations.txt"
    )

    existing_summary = (
        "SØK I DAG\n"
        "Systemforvalter – Example AS\n"
        "HASTER\n"
        "Søknadsfristen er 2026-12-10."
    )

    output_path.write_text(
        existing_summary,
        encoding="utf-8",
    )

    monkeypatch.setattr(
        module,
        "DEFAULT_DAILY_SUMMARY_PATH",
        output_path,
    )

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is True
        return result

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli(
        ["--dry-run"],
    )

    assert output_path.read_text(
        encoding="utf-8",
    ) == existing_summary


def test_cli_delivers_daily_recommendation_summary(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [
            {
                "source": "new_candidate",
                "action": "VURDER",
                "reason": "Jobbscore 78 gir anbefalingen VURDER.",
                "candidate": {
                    "title": "Systemforvalter",
                    "url": "https://example.com/jobs/systemforvalter",
                },
                "evaluation": {
                    "verified": True,
                    "job_score": 78,
                    "recommendation": "VURDER",
                },
            }
        ],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(
        *,
        dry_run=False,
    ):
        assert dry_run is False
        return result

    delivered = []

    def fake_delivery(report):
        delivered.append(report)

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    module.run_cli(
        [],
        output_path=tmp_path / "daily-job-recommendations.txt",
        delivery_func=fake_delivery,
    )

    assert [_body(report) for report in delivered] == [
        (
            "KREVER VIDERE VURDERING (ikke en anbefaling om å søke)\n\n"
            "Systemforvalter – Ukjent arbeidsgiver\n"
            "Sted: ukjent\n"
            "Frist: ukjent\n"
            "Relevante dokumenterte ferdigheter: ukjent\n"
            "Mangler for endelig vurdering: ukjent\n"
            "ANNONSE:\n"
            "https://example.com/jobs/systemforvalter"
        )
    ]


def test_cli_saves_summary_before_delivery_failure(monkeypatch, tmp_path):
    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        return {"recommendations": []}

    output_path = tmp_path / "summary.txt"

    def fail_delivery(report):
        assert output_path.read_text(encoding="utf-8") == report
        raise RuntimeError("delivery failed")

    monkeypatch.setattr(module, "main", fake_main)

    with pytest.raises(RuntimeError, match="delivery failed"):
        module.run_cli(
            [],
            output_path=output_path,
            delivery_func=fail_delivery,
        )

    assert output_path.exists()


def test_cli_dry_run_does_not_deliver_summary(monkeypatch, tmp_path):
    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        assert dry_run is True
        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "recommendations": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    delivered = []
    output_path = tmp_path / "summary.txt"
    monkeypatch.setattr(module, "main", fake_main)

    module.run_cli(
        ["--dry-run"],
        output_path=output_path,
        delivery_func=delivered.append,
    )

    assert delivered == []
    assert not output_path.exists()


def test_cli_preserves_daily_summary_when_delivery_fails(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    output_path = tmp_path / "daily-job-recommendations.txt"

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(*, dry_run=False):
        assert dry_run is False
        return result

    def failing_delivery(report):
        raise RuntimeError("Report delivery failed")

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    import pytest

    with pytest.raises(
        RuntimeError,
        match="Report delivery failed",
    ):
        module.run_cli(
            [],
            output_path=output_path,
            delivery_func=failing_delivery,
        )

    assert _body(output_path.read_text(
        encoding="utf-8",
    )) == "Ingen jobber å prioritere i dag."


def test_cli_uses_email_delivery_when_enabled(
    monkeypatch,
    tmp_path,
):
    import src.job_agent_startup_runner as module

    result = {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [],
        "duplicate_count": 0,
        "created_count": 0,
    }

    async def fake_main(*, dry_run=False):
        assert dry_run is False
        return result

    delivered = []

    def fake_delivery(report):
        delivered.append(report)

    def fake_create_email_delivery():
        return fake_delivery

    monkeypatch.setattr(
        module,
        "main",
        fake_main,
    )

    monkeypatch.setenv(
        "JOB_REPORT_EMAIL_ENABLED",
        "true",
    )

    monkeypatch.setattr(
        module,
        "create_job_report_email_delivery",
        fake_create_email_delivery,
        raising=False,
    )

    module.run_cli(
        [],
        output_path=tmp_path / "summary.txt",
    )

    assert [_body(report) for report in delivered] == [
        "Ingen jobber å prioritere i dag."
    ]


@pytest.mark.parametrize(
    ("enabled", "dry_run", "inject_delivery", "expected_factory"),
    [
        (None, False, False, False),
        ("false", False, False, False),
        (" TrUe ", False, False, True),
        ("true", True, False, False),
        ("true", False, True, False),
    ],
)
def test_cli_email_delivery_activation(
    monkeypatch, tmp_path, enabled, dry_run, inject_delivery, expected_factory,
):
    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        return {
            "action_queue": [],
            "new_candidates": [],
            "evaluated_candidates": [],
            "recommendations": [],
            "duplicate_count": 0,
            "created_count": 0,
        }

    factory_calls = []
    delivered = []

    def fake_create_email_delivery():
        factory_calls.append(True)
        return delivered.append

    monkeypatch.setattr(module, "main", fake_main)
    monkeypatch.setattr(
        module, "create_job_report_email_delivery", fake_create_email_delivery,
    )
    if enabled is None:
        monkeypatch.delenv("JOB_REPORT_EMAIL_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", enabled)

    module.run_cli(
        ["--dry-run"] if dry_run else [],
        output_path=tmp_path / "summary.txt",
        delivery_func=delivered.append if inject_delivery else None,
    )

    assert bool(factory_calls) is expected_factory
    assert [_body(report) for report in delivered] == (
        ["Ingen jobber å prioritere i dag."]
        if expected_factory or inject_delivery
        else []
    )


_PROPOSAL = {
    "action": "register_candidate",
    "position": "Systemforvalter",
    "company": None,
    "url": "https://example.com/jobs/1",
    "requires_approval": True,
}


def _proposal_result():
    return {
        "action_queue": [],
        "new_candidates": [],
        "evaluated_candidates": [],
        "recommendations": [],
        "discovery_diagnostics": {},
        "duplicate_count": 0,
        "created_count": 0,
        "registration_proposals": [_PROPOSAL],
    }


@pytest.fixture
def isolated_scheduled_run(monkeypatch, tmp_path):
    import functools
    import sqlite3

    import src.job_agent_startup_runner as module

    monkeypatch.chdir(tmp_path)
    jobs = tmp_path / "jobs.db"
    queue = tmp_path / "approvals.db"
    with sqlite3.connect(jobs) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, JobURL TEXT, Applied INTEGER, "
            "Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, Applied, Status) "
            "VALUES (105, 'Synthetic existing role', 'Existing AS', 1, 'Søkt')"
        )

    class FakeRuntime:
        db_path = jobs
        search_service = object()
        page_reader = object()

        async def readiness(self):
            return {"ready": True}

    async def fake_workflow(**kwargs):
        result = _proposal_result()
        result["registration_proposals"] = [
            {**_PROPOSAL, "company": "Synthetic AS"}
        ]
        return result

    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(jobs))
    monkeypatch.setenv("JOB_APPROVAL_DB_PATH", str(queue))
    monkeypatch.setenv("JOB_AGENT_COMMUTE_ENABLED", "false")
    monkeypatch.setenv("JOB_REPORT_EMAIL_ENABLED", "false")
    monkeypatch.setattr(module, "create_job_agent_runtime", FakeRuntime)
    monkeypatch.setattr(
        module,
        "DailyJobStartupRunner",
        functools.partial(module.DailyJobStartupRunner, workflow_func=fake_workflow),
    )
    return module, jobs, queue


def test_scheduled_main_does_not_create_approval_queue(isolated_scheduled_run):
    import asyncio

    module, jobs, queue = isolated_scheduled_run
    result = asyncio.run(module.main())

    assert result["registration_proposals"]
    assert not queue.exists()


def test_scheduled_main_does_not_update_approval_queue(isolated_scheduled_run):
    import asyncio

    from src.job_approval import JobApprovalQueue

    module, jobs, queue = isolated_scheduled_run
    approval_queue = JobApprovalQueue(db_path=jobs, queue_path=queue)
    approval_queue.propose({
        "position": "Existing proposal",
        "company_name": "Existing AS",
        "job_url": "https://example.test/existing",
    })
    before = queue.read_bytes()

    asyncio.run(module.main())

    assert queue.read_bytes() == before


def test_scheduled_runner_rejects_injected_approval_queue(
    isolated_scheduled_run,
):
    from src.job_approval import JobApprovalQueue

    module, jobs, queue = isolated_scheduled_run
    approval_queue = JobApprovalQueue(db_path=jobs, queue_path=queue)
    before = queue.read_bytes()

    with pytest.raises(TypeError, match="proposal_queue"):
        module.DailyJobStartupRunner(
            runtime=module.create_job_agent_runtime(),
            proposal_queue=approval_queue,
        )

    assert queue.read_bytes() == before


def test_scheduled_main_does_not_modify_jobs_database(isolated_scheduled_run):
    import asyncio

    module, jobs, queue = isolated_scheduled_run
    before = jobs.read_bytes()

    result = asyncio.run(module.main())

    assert result["registration_proposals"]
    assert jobs.read_bytes() == before


def test_scheduled_cli_generates_report_without_database_writes(
    isolated_scheduled_run, tmp_path
):
    from src.job_approval import JobApprovalQueue

    module, jobs, queue = isolated_scheduled_run
    JobApprovalQueue(db_path=jobs, queue_path=queue)
    before_jobs = jobs.read_bytes()
    before_queue = queue.read_bytes()
    delivered = []
    report_path = tmp_path / "report.txt"

    module.run_cli([], output_path=report_path, delivery_func=delivered.append)

    assert "Systemforvalter" in report_path.read_text(encoding="utf-8")
    assert len(delivered) == 1
    assert jobs.read_bytes() == before_jobs
    assert queue.read_bytes() == before_queue


def test_scheduled_dry_run_generates_details_without_database_writes(
    isolated_scheduled_run, capsys
):
    import json

    module, jobs, queue = isolated_scheduled_run
    before = jobs.read_bytes()

    module.run_cli(["--dry-run", "--details"])

    details = json.loads(capsys.readouterr().out)
    assert details["registration_proposals_count"] == 1
    assert details["registration_proposals"][0]["position"] == "Systemforvalter"
    assert jobs.read_bytes() == before
    assert not queue.exists()


def test_cli_dry_run_details_include_registration_proposals(
    monkeypatch, capsys
):
    import json

    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        return _proposal_result()

    monkeypatch.setattr(module, "main", fake_main)

    module.run_cli(["--dry-run", "--details"])

    output = json.loads(capsys.readouterr().out)

    assert output["registration_proposals_count"] == 1
    assert output["registration_proposals"] == [_PROPOSAL]


def test_cli_dry_run_summary_counts_proposals_without_details(
    monkeypatch, capsys
):
    import json

    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        return _proposal_result()

    monkeypatch.setattr(module, "main", fake_main)

    module.run_cli(["--dry-run"])

    output = json.loads(capsys.readouterr().out)

    assert output["registration_proposals_count"] == 1
    assert "registration_proposals" not in output


def test_cli_daily_report_includes_registration_proposals(
    monkeypatch, capsys, tmp_path
):
    import src.job_agent_startup_runner as module

    async def fake_main(*, dry_run=False):
        return _proposal_result()

    monkeypatch.setattr(module, "main", fake_main)

    module.run_cli([], output_path=tmp_path / "summary.txt")

    printed = capsys.readouterr().out
    saved = (tmp_path / "summary.txt").read_text(encoding="utf-8")

    for text in (printed, saved):
        assert "Systemforvalter – Ukjent arbeidsgiver" in text
        assert "https://example.com/jobs/1" in text
        assert "Krever godkjenning: ja" in text
