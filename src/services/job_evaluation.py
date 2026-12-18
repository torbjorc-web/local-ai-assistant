import os

from src.job_agent import (
    calculate_confidence_score,
    calculate_commute_score,
    calculate_deadline_priority,
    calculate_job_score,
    calculate_known_job_score,
    calculate_professional_match,
    calculate_requirements_match,
    calculate_technology_communication_match,
    get_candidate_cv_path,
    get_job_profile,
    is_professional_match_known,
    is_requirements_match_known,
    recommend_job,
)
from src.services.candidate_profile import (
    build_candidate_profile,
    read_cv_text,
    split_compound_skill,
)
from src.services.commute import unknown_result
from src.services.job_comparison import compare_job_ad_with_database
from src.services.job_database import find_existing_job
from src.services.job_filters import (
    deadline_decision,
    geography_decision,
    oslo_today,
    seniority_decision,
)
from src.services.jobagent_timing import measure
from src.services.job_matching import (
    match_job_ad_requirements,
    summarize_requirement_matches,
)

MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION = 60


def _documented_evidence(
    requirement_matches: list[dict],
    candidate_profile: dict,
) -> list[str]:
    documented = {
        name.casefold()
        for name, evidence in candidate_profile.get(
            "skills", {}
        ).items()
        if evidence.get("status") == "documented"
    }
    evidence = []

    for match in requirement_matches:
        if match["status"] == "matched":
            names = [match["skill"]]
        elif match["status"] == "partial":
            names = [
                part
                for part in split_compound_skill(match["skill"])
                if part.casefold() in documented
            ]
        else:
            continue

        evidence.extend(
            name for name in names if name not in evidence
        )

    return evidence


def evaluate_job_ad(
    job_ad: dict,
    db_path,
    candidate_profile: dict | None = None,
    known_fields: dict[str, bool] | None = None,
    scores: dict[str, int] | None = None,
    today=None,
    commute_provider=None,
) -> dict:
    commute_info = None

    if (
        commute_provider is not None
        and job_ad.get("commute_minutes") is None
    ):
        try:
            commute_info = commute_provider.lookup(
                job_ad.get("destination_stop_id")
                or job_ad.get("location"),
                today=today,
            )
        except Exception:
            commute_info = unknown_result(
                "error", "commute lookup failed"
            )

        job_ad = dict(job_ad)
        job_ad["commute_minutes"] = commute_info.commute_minutes

    with measure("database_comparison"):
        existing_job = find_existing_job(
            db_path,
            job_url=job_ad.get("url"),
            company_name=job_ad.get("company"),
            position=job_ad.get("position"),
        )

        history_match = (
            compare_job_ad_with_database(
                db_path, job_ad, existing_job=existing_job
            )
            if db_path is not None
            else None
        )

    geography, commute = geography_decision(
        job_ad, get_job_profile()["max_commute_minutes"]
    )
    filter_decisions = {
        "seniority": seniority_decision(job_ad),
        "geography": geography,
        "commute": commute,
        "deadline": deadline_decision(job_ad.get("deadline"), today or oslo_today()),
    }
    exclusion_reasons = [
        {"code": name, "reason": filter_decisions[name]["reason"]}
        for name, status in (
            ("seniority", "senior"),
            ("geography", "excluded"),
            ("deadline", "expired"),
        )
        if filter_decisions[name]["status"] == status
    ]

    history_status = history_match["status"] if history_match else None
    duplicate = existing_job is not None or history_status == "possible_repost"
    continue_evaluation = (
        not duplicate and history_status != "incomplete" and not exclusion_reasons
    )
    if existing_job is None and history_status == "possible_repost":
        existing_job = {
            "match_type": "possible_repost",
            "job": history_match["previous_job"],
        }

    result = {
        "duplicate": duplicate,
        "existing_job": existing_job,
        "continue_evaluation": continue_evaluation,
        "history_match": history_match,
        "filter_decisions": filter_decisions,
        "exclusion_reasons": exclusion_reasons,
        "advertisement": {
            field: job_ad.get(field)
            for field in (
                "position",
                "company",
                "location",
                "deadline",
                "url",
            )
        },
    }

    result["technology_communication"] = (
        calculate_technology_communication_match(job_ad)
    )

    result["commute"] = calculate_commute_score(job_ad)

    if commute_info is not None:
        result["commute_info"] = commute_info.to_dict()
        result["commute_info"]["hybrid"] = job_ad.get("hybrid")

    if today is not None:
        result["deadline_priority"] = calculate_deadline_priority(
            job_ad,
            today=today,
        )

    if (
        continue_evaluation
        and candidate_profile is None
        and "JOB_AGENT_CV_PATH" in os.environ
    ):
        cv_text = read_cv_text(get_candidate_cv_path())
        skills = [
            requirement["skill"]
            for requirement in job_ad.get("requirements", [])
        ]
        candidate_profile = build_candidate_profile(
            cv_text,
            skills,
        )

    if (
        continue_evaluation
        and candidate_profile is not None
    ):
        requirement_matches = match_job_ad_requirements(
            job_ad,
            candidate_profile,
        )

        requirement_match = summarize_requirement_matches(
            requirement_matches
        )

        result["requirements_match"] = (
            calculate_requirements_match(
                requirement_match
            )
        )
        result["requirements_match_known"] = (
            is_requirements_match_known(
                requirement_match
            )
        )

        result["requirement_matches"] = requirement_matches
        result["professional_match"] = (
            calculate_professional_match(
                requirement_match
            )
        )

        if scores is not None:
            job_scores = dict(scores)

            if result["professional_match"] is not None:
                job_scores["professional_match"] = (
                    result["professional_match"]
                )

                result["job_score"] = calculate_job_score(
                    job_scores
                )
                result["recommendation"] = recommend_job(
                    result["job_score"],
                    commute_minutes=job_ad.get(
                        "commute_minutes"
                    ),
                )
        else:
            known_scores = {
                name: result[name]
                for name in (
                    "professional_match",
                    "requirements_match",
                    "technology_communication",
                    "commute",
                    "deadline_priority",
                )
                if result.get(name) is not None
            }

            if known_scores:
                normalized = calculate_known_job_score(
                    known_scores
                )
                result.update(normalized)
                result["recommendation"] = None
                if (
                    result["known_weight"]
                    >= MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION
                ):
                    result["recommendation"] = recommend_job(
                        result["job_score"],
                        commute_minutes=job_ad.get(
                            "commute_minutes"
                        ),
                    )
                else:
                    result["recommendation_diagnostic"] = {
                        "status": "withheld",
                        "reason": "insufficient_known_weight",
                        "unknown_inputs": [
                            name
                            for name in (
                                "professional_match",
                                "requirements_match",
                                "technology_communication",
                                "commute",
                                "deadline_priority",
                            )
                            if result.get(name) is None
                        ],
                        "poor_inputs": [
                            name
                            for name in known_scores
                            if known_scores[name] == 0
                        ],
                        "known_weight": result["known_weight"],
                        "minimum_known_weight": (
                            MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION
                        ),
                    }

        unknown_filters = [
            name for name, decision in filter_decisions.items()
            if decision["status"] == "unknown"
        ]
        if result.get("recommendation") == "SØK" and unknown_filters:
            result["recommendation"] = "VURDER"
            result["recommendation_diagnostic"] = {
                "status": "requires_further_evaluation",
                "reason": "unresolved_eligibility",
                "unknown_inputs": unknown_filters,
            }

        result["professional_match_known"] = (
            is_professional_match_known(
                requirement_match
            )
        )

        evidence = _documented_evidence(
            requirement_matches,
            candidate_profile,
        )
        result["professional_interest"] = {
            "status": (
                "requires_further_evaluation"
                if evidence
                else "insufficient_evidence"
            ),
            "evidence": evidence,
            "missing_information": [
                name
                for name in (
                    "professional_match",
                    "requirements_match",
                    "commute",
                    "deadline_priority",
                )
                if result.get(name) is None
            ] + [
                name for name in unknown_filters
                if name not in ("commute", "deadline")
            ],
            "final_recommendation": bool(
                result.get("recommendation")
            ),
        }

        if known_fields is not None:
            confidence_fields = dict(known_fields)

            confidence_fields["requirements_match"] = (
                result["requirements_match_known"]
            )

            confidence_fields["professional_match"] = (
                result["professional_match_known"]
            )

            result["confidence_score"] = (
                calculate_confidence_score(
                    confidence_fields
                )
            )

    return result
