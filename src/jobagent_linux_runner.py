import os
from pathlib import Path, PureWindowsPath
import sys


APP_DIRECTORY = Path("/opt/jobagent/app")
INPUT_DIRECTORY = Path("/srv/jobagent/input")
REPORT_DIRECTORY = Path("/var/lib/jobagent-reports")
STATE_DIRECTORY = Path("/var/lib/jobagent-state")
LOCK_DIRECTORY = Path("/run/jobagent-runner")


def _is_within(path, directory):
    try:
        path.relative_to(directory)
    except ValueError:
        return False
    return path != directory


def _absolute_linux_path(
    environment, name, directory=None, allow_directory=False
):
    value = environment[name]
    path = Path(value)
    if not value.strip() or not path.is_absolute() or PureWindowsPath(value).drive:
        raise ValueError(f"{name} must be an absolute Linux path")

    resolved = path.resolve(strict=False)
    if directory is not None:
        allowed_directory = directory.resolve(strict=False)
        if resolved != allowed_directory and not _is_within(
            resolved, allowed_directory
        ):
            raise ValueError(f"{name} must be inside {allowed_directory}")
        if resolved == allowed_directory and not allow_directory:
            raise ValueError(f"{name} must be inside {allowed_directory}")
    return resolved


def configure_environment(environment=None):
    if sys.platform != "linux":
        raise RuntimeError("The Linux JobAgent runner requires Linux")

    if environment is None:
        environment = os.environ

    defaults = {
        "JOB_AGENT_ENABLED": "false",
        "JOB_AGENT_RUNNER_ENABLED": "false",
        "JOB_REPORT_EMAIL_ENABLED": "false",
        "PROJECT_ROOT": str(APP_DIRECTORY),
        "JOB_AGENT_DB_PATH": str(INPUT_DIRECTORY / "jobs.db"),
        "JOB_AGENT_CV_PATH": str(INPUT_DIRECTORY / "candidate.docx"),
        "JOB_REPORT_OUTPUT_PATH": str(
            REPORT_DIRECTORY / "daily-job-recommendations.txt"
        ),
        "JOB_REPORT_STATE_PATH": str(
            STATE_DIRECTORY / "job-report-last-sent.json"
        ),
        "JOB_AGENT_EXECUTION_LOCK_PATH": str(
            LOCK_DIRECTORY / "execution.lock"
        ),
        "TESSERACT_COMMAND": "/usr/bin/tesseract",
    }
    for name, value in defaults.items():
        environment.setdefault(name, value)

    email_enabled = environment["JOB_REPORT_EMAIL_ENABLED"].strip().lower()
    if email_enabled != "false":
        raise RuntimeError("email must remain disabled in the Linux runner")

    project_root = _absolute_linux_path(
        environment, "PROJECT_ROOT", APP_DIRECTORY, allow_directory=True
    )
    database_path = _absolute_linux_path(
        environment, "JOB_AGENT_DB_PATH", INPUT_DIRECTORY
    )
    cv_path = _absolute_linux_path(
        environment, "JOB_AGENT_CV_PATH", INPUT_DIRECTORY
    )
    report_path = _absolute_linux_path(
        environment, "JOB_REPORT_OUTPUT_PATH", REPORT_DIRECTORY
    )
    state_path = _absolute_linux_path(
        environment, "JOB_REPORT_STATE_PATH", STATE_DIRECTORY
    )
    lock_path = _absolute_linux_path(
        environment, "JOB_AGENT_EXECUTION_LOCK_PATH", LOCK_DIRECTORY
    )
    _absolute_linux_path(environment, "TESSERACT_COMMAND")

    writable_paths = (report_path, state_path, lock_path)
    if len(set(writable_paths)) != len(writable_paths):
        raise ValueError("Report, state, and lock paths must be separate")
    if len({path.parent for path in writable_paths}) != len(writable_paths):
        raise ValueError("Report, state, and lock directories must be separate")

    environment["PROJECT_ROOT"] = str(project_root)
    environment["JOB_AGENT_DB_PATH"] = str(database_path)
    environment["JOB_AGENT_CV_PATH"] = str(cv_path)
    environment["JOB_REPORT_OUTPUT_PATH"] = str(report_path)
    environment["JOB_REPORT_STATE_PATH"] = str(state_path)
    environment["JOB_AGENT_EXECUTION_LOCK_PATH"] = str(lock_path)
    return environment


def _reject_smtp_test_option(argv):
    arguments = sys.argv[1:] if argv is None else argv
    for argument in arguments:
        option = argument.partition("=")[0]
        if option == "--smtp-test" or (
            option.startswith("--")
            and len(option) > 2
            and "--smtp-test".startswith(option)
        ):
            raise RuntimeError("SMTP test mode is unavailable in the Linux runner")


def main(argv=None):
    configure_environment()
    _reject_smtp_test_option(argv)

    from src.config import require_job_agent_runner_enabled

    require_job_agent_runner_enabled()

    from src.job_agent_startup_runner import run_cli

    return run_cli(argv)


if __name__ == "__main__":
    main()
