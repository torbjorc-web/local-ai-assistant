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
    is_professional_match_known,
    is_requirements_match_known,
    recommend_job,
)
from src.services.candidate_profile import (
    build_candidate_profile,
    read_cv_text,
)
from src.services.job_database import find_existing_job
from src.services.job_matching import (
    match_job_ad_requirements,
    summarize_requirement_matches,
)

MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION = 60


def evaluate_job_ad(
    job_ad: dict,
    db_path,
    candidate_profile: dict | None = None,
    known_fields: dict[str, bool] | None = None,
    scores: dict[str, int] | None = None,
    today=None,
) -> dict:
    existing_job = find_existing_job(
        db_path,
        job_url=job_ad.get("url"),
        company_name=job_ad["company"],
        position=job_ad["position"],
    )

    continue_evaluation = existing_job is None

    result = {
        "duplicate": existing_job is not None,
        "existing_job": existing_job,
        "continue_evaluation": continue_evaluation,
    }

    result["technology_communication"] = (
        calculate_technology_communication_match(job_ad)
    )

    result["commute"] = calculate_commute_score(job_ad)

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
                        "known_weight": result["known_weight"],
                        "minimum_known_weight": (
                            MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION
                        ),
                    }

        result["professional_match_known"] = (
            is_professional_match_known(
                requirement_match
            )
        )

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
