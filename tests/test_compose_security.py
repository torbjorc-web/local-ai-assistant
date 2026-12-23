from pathlib import Path
import contextlib
import hashlib
import json
import os
import sqlite3
import subprocess
import textwrap
import time
import zipfile

import pytest
import yaml


REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture
def scheduled_service():
    with (REPOSITORY / "compose.yaml").open(encoding="utf-8") as file:
        services = yaml.safe_load(file)["services"]
    assert "jobagent-runner" in services, "Dedicated scheduled service is missing"
    return services["jobagent-runner"]


def _read_only_jobs_mount(service):
    for mount in service.get("volumes", []):
        if isinstance(mount, dict):
            if mount.get("target") == "/job-agent/jobs.db":
                return mount.get("read_only") is True
        elif mount.endswith(":/job-agent/jobs.db:ro"):
            return True
    return False


def test_scheduled_service_has_read_only_jobs_mount(scheduled_service):
    assert _read_only_jobs_mount(scheduled_service)
    assert scheduled_service.get("read_only") is True
    for mount in scheduled_service["volumes"]:
        if isinstance(mount, dict) and mount.get("target") == "/job-agent/jobs.db":
            assert mount.get("bind", {}).get("create_host_path") is False
            break
    else:
        pytest.fail("The jobs database must use a fail-closed bind mount")


def test_scheduled_service_is_separate_and_has_no_approval_credentials(scheduled_service):
    assert scheduled_service.get("profiles")
    assert not scheduled_service.get("ports")
    assert "extends" not in scheduled_service
    assert "env_file" not in scheduled_service
    assert not scheduled_service.get("privileged", False)
    assert "SYS_ADMIN" not in scheduled_service.get("cap_add", [])
    environment = scheduled_service.get("environment", {})
    names = (
        set(environment)
        if isinstance(environment, dict)
        else {item.partition("=")[0] for item in environment}
    )
    assert not names.intersection(
        {"JOB_APPROVAL_API_KEY", "JOB_APPROVAL_DB_PATH", "AUTH_USERNAME", "AUTH_PASSWORD_HASH"}
    )
    for mount in scheduled_service.get("volumes", []):
        if isinstance(mount, dict):
            target = mount.get("target", "")
            writable = not mount.get("read_only", False)
        else:
            parts = mount.rsplit(":", 2)
            writable = parts[-1] != "ro"
            target = parts[-2] if not writable else parts[-1]
        assert not (
            writable
            and target in {"/app/data", "/app/data/job_approvals.db"}
        ), "Scheduled service exposes the interactive approval queue"


def _compose_test_environment(tmp_path):
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(
        "ARBEIDSPLASSEN_FEED_TOKEN=synthetic\nEGO_BRIDGE_API_KEY=synthetic\n"
        "JOB_AGENT_ENABLED=true\nJOB_AGENT_RUNNER_ENABLED=true\n",
        encoding="utf-8",
    )
    allowed = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME",
        "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "APPDATA",
        "LOCALAPPDATA", "TEMP", "TMP", "PROGRAMFILES", "PROGRAMFILES(X86)",
        "PROGRAMW6432", "COMSPEC", "HOMEDRIVE", "HOMEPATH",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    return env_file, env


def test_compose_uses_the_same_configured_lock_path_as_the_host(tmp_path):
    env_file, env = _compose_test_environment(tmp_path)
    lock = tmp_path / "shared.lock"
    env["JOB_AGENT_EXECUTION_LOCK_PATH"] = str(lock)
    result = subprocess.run(
        [
            "docker", "compose", "--env-file", str(env_file),
            "--profile", "jobagent-scheduled", "config", "--format", "json",
        ],
        cwd=REPOSITORY, env=env, capture_output=True, text=True, check=True,
    )
    service = json.loads(result.stdout)["services"]["jobagent-runner"]
    mount = next(
        item for item in service["volumes"]
        if item.get("target") == "/app/data/jobagent-execution.lock"
    )
    assert Path(mount["source"]) == lock
    assert service["environment"]["JOB_AGENT_EXECUTION_LOCK_PATH"] == (
        "/app/data/jobagent-execution.lock"
    )


@pytest.fixture
def scheduled_image(scheduled_service, tmp_path):
    assert _read_only_jobs_mount(scheduled_service)
    assert scheduled_service.get("read_only") is True
    env_file, env = _compose_test_environment(tmp_path)
    command = [
        "docker", "compose", "--env-file", str(env_file),
        "--profile", scheduled_service["profiles"][0],
        "config", "--format", "json",
    ]
    result = subprocess.run(
        command, cwd=REPOSITORY, env=env, capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)["services"]["jobagent-runner"]["image"]


def _run_read_only_container(image, db_path, code):
    return subprocess.run(
        [
            "docker", "run", "--rm", "--network", "none", "--pull", "never",
            "--read-only",
            "--mount", f"type=bind,source={db_path},target=/job-agent/jobs.db,readonly",
            "--env", "PYTHONDONTWRITEBYTECODE=1",
            "--entrypoint", "python",
            image, "-c", code,
        ],
        capture_output=True, text=True, check=True,
    )


def _synthetic_database(path):
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Location TEXT, Deadline TEXT, JobURL TEXT, "
            "Applied INTEGER, Status TEXT, DateApplied TEXT, Notes TEXT, Priority TEXT)"
        )
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, Applied, Status) "
            "VALUES (105, 'Synthetic role', 'Synthetic AS', 0, 'Vurderes')"
        )


def _write_compose_override(tmp_path, mounts):
    override = tmp_path / "override.yaml"
    override.write_text(
        "services:\n  jobagent-runner:\n    network_mode: none\n"
        "    volumes: !override\n"
        + textwrap.indent(yaml.safe_dump(mounts, sort_keys=False), "      "),
        encoding="utf-8",
    )
    return override


def test_scheduled_container_can_read_but_cannot_write_or_change_status(
    scheduled_image, tmp_path
):
    db = tmp_path / "jobs.db"
    _synthetic_database(db)
    before = hashlib.sha256(db.read_bytes()).digest()
    _run_read_only_container(
        scheduled_image, db,
        """
import sqlite3
from src.job_agent import add_job_candidate, find_jobs_by_text, mark_job_as_applied
db = '/job-agent/jobs.db'
assert find_jobs_by_text(db, query='JobID 105')[0]['Status'] == 'Vurderes'
for operation in (
    lambda: add_job_candidate(db, 'New role', 'Synthetic AS'),
    lambda: mark_job_as_applied(db, 105),
):
    try:
        operation()
    except sqlite3.OperationalError as error:
        assert 'readonly' in str(error).lower() or 'read-only' in str(error).lower()
    else:
        raise AssertionError('write unexpectedly succeeded')
assert find_jobs_by_text(db, query='JobID 105')[0]['Applied'] == 0
""",
    )
    assert hashlib.sha256(db.read_bytes()).digest() == before


def test_scheduled_container_cannot_create_database_or_approval_queue(
    scheduled_image, tmp_path
):
    db = tmp_path / "jobs.db"
    _synthetic_database(db)
    before = hashlib.sha256(db.read_bytes()).digest()
    _run_read_only_container(
        scheduled_image, db,
        """
import sqlite3
from pathlib import Path
from src.job_agent import add_job_candidate
from src.job_approval import JobApprovalQueue, JobApprovalStorageError
missing = Path('/job-agent/missing.db')
queue = Path('/job-agent/job_approvals.db')
try:
    add_job_candidate(missing, 'New role', 'Synthetic AS')
except sqlite3.OperationalError:
    pass
else:
    raise AssertionError('missing database unexpectedly created')
try:
    sqlite3.connect(str(missing))
except sqlite3.OperationalError:
    pass
else:
    raise AssertionError('unrestricted SQLite unexpectedly created a database')
try:
    JobApprovalQueue(db_path='/job-agent/jobs.db', queue_path=queue)
except (JobApprovalStorageError, sqlite3.OperationalError):
    pass
else:
    raise AssertionError('approval queue unexpectedly created')
assert not missing.exists()
assert not queue.exists()
""",
    )
    assert hashlib.sha256(db.read_bytes()).digest() == before


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows Docker Desktop")
def test_execution_lock_excludes_windows_and_docker_processes(
    scheduled_service, scheduled_image, tmp_path
):
    from src.jobagent_execution_lock import (
        JobAgentAlreadyRunningError,
        jobagent_execution_lock,
    )

    lock_mount = next(
        mount for mount in scheduled_service["volumes"]
        if isinstance(mount, dict)
        and mount.get("target") == "/app/data/jobagent-execution.lock"
    )
    assert not lock_mount.get("read_only", False)
    assert lock_mount["bind"]["create_host_path"] is False
    lock = tmp_path / "execution.lock"
    lock.touch()
    common = [
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--pull", "never",
        "--mount", f"type=bind,source={tmp_path},target=/mnt",
        "--mount", f"type=bind,source={lock},target=/app/data/jobagent-execution.lock",
        "--mount", f"type=bind,source={REPOSITORY / 'src'},target=/app/src,readonly",
        "-e", "JOB_AGENT_EXECUTION_LOCK_PATH=/app/data/jobagent-execution.lock",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "--entrypoint", "python", scheduled_image, "-c",
    ]
    attempt = """
from pathlib import Path
from src.jobagent_execution_lock import jobagent_execution_lock
with jobagent_execution_lock():
    Path('/mnt/delivered').write_text('synthetic')
"""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("JOB_AGENT_EXECUTION_LOCK_PATH", str(lock))
        with jobagent_execution_lock():
            blocked = subprocess.run(
                common + [attempt], capture_output=True, text=True, timeout=60,
            )
            assert blocked.returncode != 0
            assert not (tmp_path / "delivered").exists()
        allowed = subprocess.run(
            common + [attempt], capture_output=True, text=True, timeout=60,
        )
        assert allowed.returncode == 0, allowed.stderr
        assert (tmp_path / "delivered").read_text() == "synthetic"
        (tmp_path / "delivered").unlink()

        holder_code = """
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path
from src.jobagent_execution_lock import JobAgentAlreadyRunningError, jobagent_execution_lock
def competing_thread():
    with jobagent_execution_lock():
        raise AssertionError('Thread acquired an active lock')
with jobagent_execution_lock():
    with ThreadPoolExecutor(max_workers=1) as executor:
        try:
            executor.submit(competing_thread).result(timeout=5)
        except JobAgentAlreadyRunningError:
            pass
        else:
            raise AssertionError('Thread did not report lock contention')
    Path('/mnt/ready').touch()
    deadline = time.monotonic() + 40
    while not Path('/mnt/release').exists():
        if time.monotonic() > deadline:
            raise RuntimeError('Synthetic holder timed out')
        time.sleep(0.05)
"""
        holder = subprocess.Popen(
            common + [holder_code], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 20
            while not (tmp_path / "ready").exists():
                if holder.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("Synthetic Docker holder did not acquire the lock")
                time.sleep(0.05)
            with pytest.raises(JobAgentAlreadyRunningError):
                with jobagent_execution_lock():
                    pytest.fail("Windows process entered while Docker held the lock")
            blocked = subprocess.run(
                common + [attempt], capture_output=True, text=True, timeout=60,
            )
            assert blocked.returncode != 0
            assert not (tmp_path / "delivered").exists()
        finally:
            (tmp_path / "release").touch()
            stdout, stderr = holder.communicate(timeout=50)
        assert holder.returncode == 0, (stdout, stderr)
        with jobagent_execution_lock():
            pass


def test_scheduled_compose_runs_read_only_with_persistent_report_and_deduplication(
    scheduled_service, scheduled_image, tmp_path
):
    assert _read_only_jobs_mount(scheduled_service)
    assert scheduled_service.get("read_only") is True
    db = tmp_path / "jobs.db"
    report = tmp_path / "report.txt"
    state = tmp_path / "delivery.json"
    config = tmp_path / "search.toml"
    cv = tmp_path / "candidate.docx"
    lock = tmp_path / "execution.lock"
    _synthetic_database(db)
    report.write_text("original report", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    lock.touch()
    subprocess.run(
        [
            "docker", "run", "--rm", "--network", "none", "--pull", "never",
            "--user", "0:0",
            "--mount", f"type=bind,source={state},target=/state.json",
            "--mount", f"type=bind,source={report},target=/report.txt",
            "--mount", f"type=bind,source={lock},target=/lock",
            "--entrypoint", "python", scheduled_image, "-c",
            "import os; os.chown('/state.json', 0, 0); "
            "os.chown('/report.txt', 0, 0); os.chown('/lock', 0, 0); "
            "os.chmod('/state.json', 0o644)",
        ],
        capture_output=True, text=True, check=True,
    )
    config.write_text(
        'preferred_roles = ["systemforvalter"]\n'
        'preferred_locations = ["Drammen"]\n'
        'excluded_locations = ["Ostfold"]\n'
        "max_commute_minutes = 60\n",
        encoding="utf-8",
    )
    with zipfile.ZipFile(cv, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Skills: SQL</w:t></w:r></w:p></w:body></w:document>",
        )
    before = hashlib.sha256(db.read_bytes()).digest()
    mounts = [
        mount for mount in scheduled_service["volumes"]
        if isinstance(mount, dict) and mount.get("target", "").startswith("/dev/")
    ] + [
        {"type": "bind", "source": str(db), "target": "/job-agent/jobs.db", "read_only": True},
        {"type": "bind", "source": str(cv), "target": "/job-agent/candidate.docx", "read_only": True},
        {"type": "bind", "source": str(config), "target": "/app/data/job_search.toml", "read_only": True},
        {"type": "bind", "source": str(report), "target": "/app/data/logs/daily-job-recommendations.txt"},
        {"type": "bind", "source": str(state), "target": "/app/data/job-report-last-sent.json"},
        {"type": "bind", "source": str(lock), "target": "/app/data/jobagent-execution.lock"},
        {"type": "bind", "source": str(REPOSITORY / "src"), "target": "/app/src", "read_only": True},
    ]
    override = _write_compose_override(tmp_path, mounts)
    env_file, env = _compose_test_environment(tmp_path)
    code = r"""
import functools, os, sqlite3, ssl, stat
from pathlib import Path
from unittest.mock import patch
from src import job_agent, job_agent_startup_runner as runner
from src.job_approval import JobApprovalQueue, JobApprovalStorageError
from src.job_report_delivery import create_job_report_email_delivery
from src.services.candidate_profile import read_cv_text

assert 'Skills: SQL' in read_cv_text(Path('/job-agent/candidate.docx'))
status = Path('/proc/self/status').read_text(encoding='utf-8')
assert 'CapEff:\t0000000000000000' in status
assert 'NoNewPrivs:\t1' in status
assert Path('/dev/null').is_char_device()
assert Path('/dev/urandom').is_char_device()
assert len(ssl.RAND_bytes(16)) == 16
assert stat.S_IMODE(Path('/app/data/job-report-last-sent.json').stat().st_mode) == 0o644
for operation in (
    lambda: job_agent.add_job_candidate('/job-agent/jobs.db', 'New role', 'Synthetic AS'),
    lambda: job_agent.mark_job_as_applied('/job-agent/jobs.db', 105),
):
    try:
        operation()
    except sqlite3.OperationalError as error:
        assert 'readonly' in str(error).lower() or 'read-only' in str(error).lower()
    else:
        raise AssertionError('database write unexpectedly succeeded')
for queue in (
    '/job-agent/job_approvals.db', '/app/data/job_approvals.db',
    '/app/data/logs/job_approvals.db', '/tmp/job_approvals.db',
    '/dev/job_approvals.db', '/dev/shm/job_approvals.db',
    '/dev/mqueue/job_approvals.db',
):
    try:
        JobApprovalQueue(db_path='/job-agent/jobs.db', queue_path=queue)
    except (JobApprovalStorageError, sqlite3.OperationalError):
        pass
    else:
        raise AssertionError('approval queue unexpectedly created')
    assert not Path(queue).exists()
try:
    sqlite3.connect('/job-agent/missing.db')
except sqlite3.OperationalError:
    pass
else:
    raise AssertionError('missing database unexpectedly created')

candidate = {'source': 'web', 'title': 'Synthetic system role',
             'url': 'https://www.finn.no/job/ad/999221007'}
def discover(profile, **kwargs):
    return [candidate]
async def evaluate(candidate, **kwargs):
    return {'verified': True, 'duplicate': False, 'continue_evaluation': True,
            'job_score': 85, 'recommendation': 'S\u00d8K',
            'job_ad': {'position': 'Synthetic system role',
                       'company': 'Synthetic AS', 'url': candidate['url']}}
class Runtime:
    db_path = '/job-agent/jobs.db'
    search_service = object()
    page_reader = object()
    async def readiness(self):
        return {'ready': True}
workflow = functools.partial(job_agent.run_daily_job_workflow,
    discover_candidates_func=discover, evaluate_candidate_func=evaluate,
    verify_action_queue_job_func=None)
original_runner = runner.DailyJobStartupRunner
def isolated_runner(**kwargs):
    return original_runner(workflow_func=workflow, **kwargs)
sent = []
def fake_delivery(**kwargs):
    sent.append(kwargs['report'])
def delivery_factory():
    return create_job_report_email_delivery(deliver_func=fake_delivery)
report = Path('/app/data/logs/daily-job-recommendations.txt')
state = Path('/app/data/job-report-last-sent.json')
before_report, before_state = report.read_bytes(), state.read_bytes()
with patch.object(runner, 'create_job_agent_runtime', Runtime), \
     patch.object(runner, 'DailyJobStartupRunner', isolated_runner), \
     patch.object(runner, 'create_commute_provider', lambda: None), \
     patch.object(runner, 'create_job_report_email_delivery', delivery_factory):
    dry_result = runner.run_cli(['--dry-run'])
    assert dry_result['created_count'] == 0
    assert report.read_bytes() == before_report and state.read_bytes() == before_state
    assert not sent
    result = runner.run_cli([])
assert result['created_count'] == 0 and result['registration_proposals']
assert len(sent) == int(os.environ['EXPECT_DELIVERIES'])
assert 'Synthetic system role' in report.read_text(encoding='utf-8')
if sent:
    assert state.read_bytes() != before_state
else:
    assert state.read_bytes() == before_state
assert not Path('/app/data/job_approvals.db').exists()
"""
    common = [
        "docker", "compose", "--env-file", str(env_file),
        "--profile", scheduled_service["profiles"][0],
        "-f", str(REPOSITORY / "compose.yaml"), "-f", str(override),
        "run", "--rm", "--no-deps", "--pull", "never", "-T",
        "-e", "JOB_REPORT_EMAIL_ENABLED=true",
        "-e", "JOB_REPORT_EMAIL_TO=synthetic@example.test",
        "-e", "JOB_REPORT_EMAIL_FROM=synthetic@example.test",
        "-e", "JOB_REPORT_SMTP_HOST=synthetic",
        "-e", "JOB_REPORT_SMTP_PORT=25",
        "-e", "JOB_REPORT_SMTP_PASSWORD=synthetic",
    ]
    for expected in ("1", "0"):
        command = common + [
            "-e", f"EXPECT_DELIVERIES={expected}",
            "--entrypoint", "python", "jobagent-runner", "-c", code,
        ]
        subprocess.run(
            command, cwd=REPOSITORY, env=env, text=True, check=True
        )
    assert hashlib.sha256(db.read_bytes()).digest() == before


@pytest.mark.parametrize(
    ("service", "binding"),
    [
        ("assistant", "127.0.0.1:8000:8000"),
        ("ollama", "127.0.0.1:11434:11434"),
        ("searxng", "127.0.0.1:8080:8080"),
    ],
)
def test_service_port_is_bound_to_localhost(service, binding):
    compose_path = (
        Path(__file__).resolve().parents[1]
        / "compose.yaml"
    )

    with compose_path.open(encoding="utf-8") as file:
        compose = yaml.safe_load(file)

    ports = compose["services"][service]["ports"]

    assert ports == [binding]
