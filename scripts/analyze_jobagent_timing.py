import argparse
import io
import json
import math
import re
from pathlib import Path
from typing import Iterable


PHASES = {
    "workflow", "discovery", "arbeidsplassen_request", "searxng_search",
    "candidate_normalization", "finn_result_page", "finn_result_page_read",
    "finn_result_page_parsing", "finn_candidate_normalization",
    "advertisement_read", "advertisement_parsing", "candidate_evaluation",
    "database_comparison", "report_formatting", "registration_proposal_formatting",
}
STATUSES = {"success", "failure", "cancelled"}
MAX_RECORD_SIZE = 1024 * 1024
NEW_EVENT = re.compile(r'\{\s*"event"\s*:\s*"jobagent_timing"')
DOCKER_PREFIX = re.compile(r"^\s*docker\s*:\s?", re.IGNORECASE)


def _object_end(text: str) -> int | None:
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def analyze_lines(lines: Iterable[str]) -> dict:
    phases: dict[str, dict] = {}
    invalid = 0
    workflow_statuses = []
    pending = ""

    def consume(record: str) -> None:
        nonlocal invalid
        try:
            value, _ = json.JSONDecoder().raw_decode(record)
        except json.JSONDecodeError:
            if "jobagent_timing" in record:
                invalid += 1
            return
        if not isinstance(value, dict) or value.get("event") != "jobagent_timing":
            return
        phase = value.get("phase")
        status = value.get("status")
        duration = value.get("duration_ms")
        if (
            not isinstance(phase, str) or phase not in PHASES
            or not isinstance(status, str) or status not in STATUSES
            or isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or duration < 0
        ):
            invalid += 1
            return
        if phase not in phases:
            phases[phase] = {
                "success": 0, "failure": 0, "cancelled": 0,
                "total_ms": 0.0, "max_ms": 0.0,
            }
        summary = phases[phase]
        summary[status] += 1
        summary["total_ms"] += duration
        summary["max_ms"] = max(summary["max_ms"], duration)
        if phase == "workflow":
            workflow_statuses.append(status)

    for raw_line in lines:
        line = DOCKER_PREFIX.sub("", raw_line).strip()
        start = NEW_EVENT.search(line)
        if pending and start:
            if "jobagent_timing" in pending:
                invalid += 1
            pending = ""
        if not pending:
            position = start.start() if start else line.find("{")
            if position == -1:
                continue
            pending = line[position:]
        else:
            pending += line
        end = _object_end(pending)
        while end is not None:
            consume(pending[:end])
            next_event = NEW_EVENT.search(pending, end)
            pending = pending[next_event.start():] if next_event else ""
            end = _object_end(pending) if pending else None
        if len(pending) > MAX_RECORD_SIZE:
            if "jobagent_timing" in pending:
                invalid += 1
            pending = ""

    if "jobagent_timing" in pending:
        invalid += 1

    for summary in phases.values():
        count = summary["success"] + summary["failure"] + summary["cancelled"]
        summary["average_ms"] = summary["total_ms"] / count

    if len(workflow_statuses) == 1:
        workflow_status = {
            "success": "completed", "failure": "failure", "cancelled": "cancelled",
        }[workflow_statuses[0]]
    elif len(workflow_statuses) > 1:
        workflow_status = "multiple_workflows"
    else:
        workflow_status = "unconfirmed"

    return {
        "workflow_status": workflow_status,
        "invalid_or_incomplete_events": invalid,
        "overlap_note": (
            "Workflow, discovery, candidate_evaluation, finn_result_page and "
            "report_formatting can include nested phases; do not sum across phases."
        ),
        "phases": phases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Summarize timing events from one JobAgent run."
    )
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    with args.log.open("rb") as binary:
        prefix = binary.peek(4)[:4]
        encoding = "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        with io.TextIOWrapper(binary, encoding=encoding) as text:
            report = analyze_lines(text)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
