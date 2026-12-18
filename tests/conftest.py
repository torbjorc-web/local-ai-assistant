import pytest


@pytest.fixture(autouse=True)
def isolate_jobagent_lock(request, monkeypatch, tmp_path_factory):
    if request.node.path.name in {
        "test_daily_job_agent_script.py",
        "test_daily_report_quality.py",
        "test_job_agent_startup_runner.py",
        "test_job_reporting_diagnostics.py",
        "test_jobagent_timing.py",
    }:
        path = tmp_path_factory.mktemp("jobagent-lock") / "execution.lock"
        monkeypatch.setenv("JOB_AGENT_EXECUTION_LOCK_PATH", str(path))
