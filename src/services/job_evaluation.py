import os
import re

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
    match_qualification_group,
    summarize_requirement_matches,
)

MINIMUM_KNOWN_WEIGHT_FOR_RECOMMENDATION = 60


def _document_system_responsibilities_known(job_ad: dict) -> bool:
    tasks = job_ad.get("work_tasks")
    if not isinstance(tasks, list):
        return False
    for task in tasks:
        if not isinstance(task, str):
            continue
        text = task.casefold()
        if re.search(r"\b(?:ikke|ingen|uten)\b", text):
            continue
        if (
            re.search(
                r"\b(?:forvalt\w*|administr\w*|drift\w*|konfigur\w*|migrer\w*|"
                r"utvikl\w*|automatis\w*|digitaliser\w*|forbedr\w*|"
                r"innfør\w*|implementer\w*|systemadministr\w*|systemforvalt\w*|"
                r"brukerstøtte|opplær\w*)",
                text,
            )
            and re.search(
                r"\b(?:\w*system\w*|digital\w*|elements\b|cloud\b|"
                r"arbeidsflyt\w*|arbeidsprosess\w*|automatis\w*)",
                text,
            )
        ):
            return True
    return False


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


def _conditional_requirement_matches(job_ad: dict) -> list[dict]:
    matches = []
    position = str(job_ad.get("position") or "").casefold()

    for requirement in job_ad.get("conditional_requirements", []):
        applies_to = requirement.get("applies_to_role_level")
        status = "unknown"
        required = True
        if applies_to == "seniorrådgiver":
            senior_role = re.search(r"\bsenior[\s-]*rådgiver\b", position)
            standard_role = re.search(
                r"\brådgiver\b",
                re.sub(r"\bsenior[\s-]*rådgiver\b", "", position),
            )
            unclear_role = (
                not position
                or bool(re.search(r"\b(?:uavklart|ukjent|ikke oppgitt)\b", position))
            )
            if standard_role and not senior_role:
                status = "not_applicable"
                required = False
            elif not senior_role and not unclear_role:
                required = False

        matches.append({
            "skill": requirement.get("source_text", requirement.get("skill")),
            "status": status,
            "required": required,
            "conditional_requirement": True,
            "applies_to_role_level": applies_to,
            "minimum_years": requirement.get("minimum_years"),
            "source_text": requirement.get("source_text"),
        })

    return matches


def evaluate_job_ad(
    job_ad: dict,
    db_path,
    candidate_profile: dict | None = None,
    known_fields: dict[str, bool] | None = None,
    scores: dict[str, int] | None = None,
    today=None,
    commute_provider=None,
    trusted_qualification_assessments: list[dict] | None = None,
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
    assess_qualifications = continue_evaluation or (
        not duplicate
        and history_status != "incomplete"
        and bool(exclusion_reasons)
        and all(reason["code"] == "seniority" for reason in exclusion_reasons)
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
    coverage_uncertain = job_ad.get("requirements_coverage_uncertain", [])
    if not isinstance(coverage_uncertain, list):
        raise ValueError("requirements_coverage_uncertain must be a list.")
    if coverage_uncertain:
        result["requirements_coverage_uncertain"] = coverage_uncertain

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
        assess_qualifications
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
        assess_qualifications
        and candidate_profile is not None
    ):
        conditional_matches = _conditional_requirement_matches(job_ad)
        if conditional_matches:
            result["conditional_requirement_matches"] = conditional_matches
        required_conditional_matches = [
            match for match in conditional_matches
            if match["required"] is True
        ]
        requirement_matches = match_job_ad_requirements(
            job_ad,
            candidate_profile,
        )
        requirement_matches.extend(required_conditional_matches)
        group_matches = [
            match_qualification_group(
                group,
                candidate_profile,
                job_ad.get("url"),
                trusted_assessments=trusted_qualification_assessments,
                advertisement_id=(
                    job_ad.get("advertisement_id") or job_ad.get("url")
                ),
            )
            for group in job_ad.get("qualification_groups", [])
        ]
        requirement_matches.extend(group_matches)
        requirement_matches.extend(
            {"skill": text, "status": "unknown", "required": True}
            for text in job_ad.get("unparsed_required", [])
        )
        skill_matches = match_job_ad_requirements(
            {
                "requirements": [
                    {key: value for key, value in requirement.items() if key != "minimum_years"}
                    for requirement in job_ad.get("requirements", [])
                    if requirement.get("required") is True
                ]
            },
            candidate_profile,
        )
        skill_matches.extend(
            match for match in group_matches if match["required"] is True
        )
        skill_matches.extend(
            {
                "skill": match["skill"],
                "status": match["status"],
                "required": match["required"],
            }
            for match in required_conditional_matches
        )
        unknown_skills = [
            match["skill"] for match in skill_matches
            if match["status"] != "matched"
        ] + list(job_ad.get("unparsed_required", []))
        complete_skills = (
            bool(skill_matches) and not unknown_skills
        )
        result["professional_evaluation"] = {
            "complete": complete_skills,
            "reason": (
                "Identifiserte obligatoriske kompetansekrav er dokumentert; erfaringens varighet vurderes separat."
                if complete_skills
                else "Kompetansekrav mangler eller er ikke tilstrekkelig dokumentert."
            ),
            "evidence": _documented_evidence(skill_matches, candidate_profile),
            "unknown": unknown_skills,
            "matches": skill_matches,
        }

        mandatory_matches = [
            match for match in requirement_matches if match["required"] is True
        ]
        requirement_match = summarize_requirement_matches(mandatory_matches)

        result["requirements_match"] = (
            calculate_requirements_match(
                requirement_match
            )
        )
        result["requirements_match_known"] = (
            not coverage_uncertain
            and bool(mandatory_matches)
            and is_requirements_match_known(requirement_match)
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

        position = str(job_ad.get("position") or "").casefold()
        document_role = any(term in position for term in ("dokument", "arkiv"))
        unknown_responsibilities = (
            document_role and not _document_system_responsibilities_known(job_ad)
        )
        unknown_mandatory = bool(requirement_matches) and (
            not mandatory_matches
            or any(match["status"] != "matched" for match in mandatory_matches)
        )
        unresolved_professional = (
            (["work_tasks"] if unknown_responsibilities else [])
            + (["mandatory_requirements"] if unknown_mandatory else [])
            + (["requirements_coverage"] if coverage_uncertain else [])
        )
        if unresolved_professional and result.get("recommendation") != "STYR UNNA":
            result["job_score"] = None
            result["recommendation"] = None
            result["recommendation_diagnostic"] = {
                "status": "requires_further_evaluation",
                "reason": "unresolved_professional_relevance",
                "unknown_inputs": unresolved_professional,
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

        if not continue_evaluation:
            result["recommendation"] = None
            result["recommendation_diagnostic"] = {
                "status": "excluded",
                "reason": "seniority_not_prioritized",
            }

        result["professional_match_known"] = (
            bool(mandatory_matches) and is_professional_match_known(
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
            ] + unresolved_professional,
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

    result.setdefault("professional_match", None)
    result.setdefault("requirements_match", None)
    result.setdefault("recommendation", None)
    result.setdefault("professional_evaluation", {
        "complete": False,
        "reason": (
            "Kompetansen ble ikke vurdert på grunn av historikk eller filtre."
            if not assess_qualifications
            else "Kompetansen ble ikke vurdert fordi kandidatprofilen mangler."
        ),
        "evidence": [],
        "unknown": [],
        "matches": [],
    })
    result["seniority"] = filter_decisions["seniority"]
    mandatory = [
        match for match in result.get("requirement_matches", [])
        if match.get("required") is True
    ]
    mandatory_known = not coverage_uncertain and bool(mandatory) and all(
        match.get("status") == "matched" for match in mandatory
    )
    result["mandatory_requirements"] = {
        "status": "matched" if mandatory_known else "unknown",
        "reason": (
            "Alle identifiserte obligatoriske krav er dokumentert."
            if mandatory_known
            else "Kravene ble ikke vurdert på grunn av historikk eller filtre."
            if not assess_qualifications
            else "Kravene ble ikke vurdert fordi kandidatprofilen mangler."
            if candidate_profile is None
            else "Kravdekningen er uavklart."
            if coverage_uncertain
            else "Obligatoriske krav mangler eller er ikke dokumentert."
        ),
        "matches": mandatory,
    }
    result["energy_match"] = scores.get("energy_match") if scores is not None else None
    result["assessment_status"] = {
        "professional_match": {
            "status": "known" if result["professional_match"] is not None else "unknown",
            "reason": (
                "Identifiserte obligatoriske krav er dokumentert."
                if result["professional_match"] is not None
                else "Faglig samsvar kan ikke fastslås fra tilgjengelige krav og CV."
            ),
        },
        "requirements_match": {
            "status": (
                "known"
                if result["requirements_match"] is not None and not coverage_uncertain
                else "unknown"
            ),
            "reason": (
                "Identifiserte obligatoriske krav er dokumentert."
                if result["requirements_match"] is not None and not coverage_uncertain
                else "Obligatoriske krav er ikke tilstrekkelig avklart."
            ),
        },
        "energy_match": {
            "status": "known" if result["energy_match"] is not None else "unknown",
            "reason": (
                "Energivurdering er oppgitt."
                if result["energy_match"] is not None
                else "Tilgjengelige opplysninger gir ikke grunnlag for å vurdere energibehov."
            ),
        },
    }
    result["reasoning"] = (
        (result.get("recommendation_diagnostic") or {}).get("reason")
        or (", ".join(reason["reason"] for reason in exclusion_reasons))
        or ("Historikktreff hindrer ny vurdering." if duplicate else None)
        or ("Historikken er ikke tilstrekkelig avklart." if history_status == "incomplete" else None)
        or (
            "Anbefalingen bygger på tilgjengelige dokumenterte opplysninger."
            if result["recommendation"]
            else "Det finnes ikke tilstrekkelig grunnlag for en anbefaling."
        )
    )
    return result
