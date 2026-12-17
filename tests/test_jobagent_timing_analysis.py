import json
import subprocess
import sys
from pathlib import Path


def event(phase, duration, status="success", **extra):
    return {
        "event": "jobagent_timing",
        "phase": phase,
        "duration_ms": duration,
        "status": status,
        **extra,
    }


def test_analyzes_prefixed_multiline_events_without_overlapping_sums():
    from scripts.analyze_jobagent_timing import analyze_lines

    lines = [
        "docker : " + json.dumps(event("candidate_evaluation", 5)),
        'docker : {"event": "jobagent_timing",',
        'docker : "phase": "advertisement_read",',
        'docker : "duration_ms": 3, "status": "success"}',
        json.dumps(event("candidate_evaluation", 10, "failure")),
        json.dumps(event("workflow", 30)),
    ]
    report = analyze_lines(lines)

    assert report["workflow_status"] == "completed"
    assert report["invalid_or_incomplete_events"] == 0
    phase = report["phases"]["candidate_evaluation"]
    assert phase == {
        "success": 1, "failure": 1, "cancelled": 0,
        "total_ms": 15, "average_ms": 7.5, "max_ms": 10,
    }
    assert report["phases"]["advertisement_read"]["total_ms"] == 3
    assert "total_ms" not in report


def test_incomplete_and_invalid_events_are_counted_without_exposing_content():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        "docker : " + json.dumps(event("advertisement_read", 7, token="secret-token")),
        '{"event":"jobagent_timing","phase":"candidate_evaluation","duration_ms":',
    ])
    assert report["workflow_status"] == "unconfirmed"
    assert report["invalid_or_incomplete_events"] == 1
    assert report["phases"]["advertisement_read"]["success"] == 1
    assert "secret-token" not in json.dumps(report)


def test_cancelled_workflow_and_completed_operations_remain_visible():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        json.dumps(event("searxng_search", 2)),
        json.dumps(event("advertisement_read", 5, "cancelled")),
        json.dumps(event("workflow", 15, "cancelled")),
    ])
    assert report["workflow_status"] == "cancelled"
    assert report["phases"]["searxng_search"]["success"] == 1
    assert report["phases"]["advertisement_read"]["cancelled"] == 1


def test_malformed_record_does_not_consume_following_valid_event():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        '{"event":"jobagent_timing","phase":"candidate_evaluation",',
        "docker : " + json.dumps(event("workflow", 20, "failure")),
    ])
    assert report["invalid_or_incomplete_events"] == 1
    assert report["workflow_status"] == "failure"


def test_incomplete_event_fields_are_rejected():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        json.dumps({"event": "jobagent_timing", "phase": "workflow"}),
        json.dumps(event("workflow", -1)),
        json.dumps(event("workflow", 1, "unknown")),
    ])
    assert report["invalid_or_incomplete_events"] == 3
    assert report["workflow_status"] == "unconfirmed"


def test_powershell_wrapping_inside_json_key_is_reassembled():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        '{"event":"jobagent_timing","phase":"candidate_evaluation",'
        '"duration_ms":42,"status":"success","candidate_',
        'index": 1}',
    ])
    assert report["invalid_or_incomplete_events"] == 0
    assert report["phases"]["candidate_evaluation"]["success"] == 1


def test_multiple_timing_events_on_one_line_are_all_counted():
    from scripts.analyze_jobagent_timing import analyze_lines

    report = analyze_lines([
        json.dumps(event("searxng_search", 2))
        + " docker : "
        + json.dumps(event("workflow", 10)),
    ])
    assert report["phases"]["searxng_search"]["success"] == 1
    assert report["workflow_status"] == "completed"


def test_cli_reads_powershell_utf16_log_without_disclosing_raw_content(tmp_path):
    log = tmp_path / "timing.log"
    log.write_text(
        'docker : {"event":"jobagent_timing","phase":"candidate_evaluation",'
        '"duration_ms":42,"status":"success","candidate_\n'
        'index":1,"token":"secret-token"}\n',
        encoding="utf-16",
    )
    process = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "scripts" / "analyze_jobagent_timing.py"),
            str(log),
        ],
        check=True, capture_output=True, text=True,
    )
    report = json.loads(process.stdout)
    assert report["phases"]["candidate_evaluation"]["success"] == 1
    assert report["workflow_status"] == "unconfirmed"
    assert "secret-token" not in process.stdout
