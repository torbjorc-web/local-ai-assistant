def match_requirement(requirement: dict, candidate_profile: dict) -> dict:
    from src.services.candidate_profile import split_compound_skill

    skill = requirement["skill"]
    required = requirement.get("required", False)
    minimum_years = requirement.get("minimum_years")

    skill_evidence = candidate_profile.get("skills", {}).get(skill)

    if minimum_years is not None:
        status = "unknown"
    elif skill_evidence and skill_evidence.get("status") == "documented":
        status = "matched"
    else:
        parts = split_compound_skill(skill)
        profile_skills = {
            name.casefold(): evidence
            for name, evidence in candidate_profile.get(
                "skills", {}
            ).items()
        }
        documented_parts = [
            part
            for part in parts
            if profile_skills.get(part.casefold(), {}).get("status")
            == "documented"
        ]

        if len(parts) > 1 and len(documented_parts) == len(parts):
            status = "matched"
        elif len(parts) > 1 and documented_parts:
            status = "partial"
        else:
            status = "unknown"

    return {
        "skill": skill,
        "status": status,
        "required": required,
    }


def match_job_ad_requirements(
    job_ad: dict,
    candidate_profile: dict,
) -> list[dict]:
    return [
        match_requirement(requirement, candidate_profile)
        for requirement in job_ad.get("requirements", [])
    ]


def combine_qualification_statuses(operator: str, statuses: list[str]) -> str:
    if operator not in {"OR", "AND"} or not statuses or any(
        status not in {"VERIFIED", "UNKNOWN", "NOT_MET"} for status in statuses
    ):
        raise ValueError("Invalid qualification group operator or status")
    if operator == "OR":
        if "VERIFIED" in statuses:
            return "VERIFIED"
        return "NOT_MET" if all(status == "NOT_MET" for status in statuses) else "UNKNOWN"
    if "NOT_MET" in statuses:
        return "NOT_MET"
    return "VERIFIED" if all(status == "VERIFIED" for status in statuses) else "UNKNOWN"


def match_qualification_group(group: dict, candidate_profile: dict, job_url: str | None) -> dict:
    statuses = []
    for alternative in group["alternatives"]:
        kind = alternative["type"]
        evidence_key = {
            "education": "education_evidence",
            "experience": "experience_evidence",
        }[kind]
        evidence = {
            item["id"]: item for item in candidate_profile.get(evidence_key, [])
        }
        outcomes = set()
        for assessment in candidate_profile.get("qualification_assessments", []):
            if (
                not job_url
                or assessment.get("job_url") != job_url
                or assessment.get("source_text") != group["source_text"]
                or assessment.get("alternative_type") != kind
                or not isinstance(assessment.get("source"), str)
                or not assessment["source"].strip()
            ):
                continue
            if (
                assessment.get("status") == "CONTRADICTED"
                and assessment.get("scope") == "ENTIRE_ALTERNATIVE"
                and candidate_profile.get("qualification_evidence_version")
                and assessment.get("qualification_evidence_version")
                == candidate_profile["qualification_evidence_version"]
            ):
                outcomes.add("NOT_MET")
                continue
            item = evidence.get(assessment.get("evidence_id"))
            if (
                assessment.get("status") != "VERIFIED"
                or assessment.get("relevance") != "VERIFIED"
                or (kind == "experience" and alternative.get("equivalence_required")
                    and assessment.get("equivalence") != "VERIFIED")
                or not item or item.get("status") != "VERIFIED"
            ):
                continue
            if kind == "education" and item.get("completion_status") != "COMPLETED":
                continue
            if kind == "education" and (
                str(item.get("degree_title", "")).casefold().startswith("cand.mag.")
                or (
                    group["source_text"].casefold().startswith("bachelor ")
                    and str(item.get("degree_title", "")).casefold() != "bachelorgrad"
                )
            ) and assessment.get("equivalence") != "VERIFIED":
                continue
            if kind == "experience" and item.get("context") != "WORK":
                continue
            outcomes.add("VERIFIED")
        statuses.append(next(iter(outcomes)) if len(outcomes) == 1 else "UNKNOWN")
    group_status = combine_qualification_statuses(group["operator"], statuses)
    return {
        "skill": group["source_text"],
        "status": "matched" if group_status == "VERIFIED" else "unknown",
        "required": group["required"],
        "qualification_status": group_status,
    }


def summarize_requirement_matches(
    matches: list[dict],
) -> dict:
    result = {
        "matched": [
            match["skill"]
            for match in matches
            if match["status"] == "matched"
        ],
        "unknown": [
            match["skill"]
            for match in matches
            if match["status"] == "unknown"
        ],
    }

    partial = [
        match["skill"]
        for match in matches
        if match["status"] == "partial"
    ]
    if partial:
        result["partial"] = partial
        result = {
            "matched": result["matched"],
            "partial": partial,
            "unknown": result["unknown"],
        }

    return result
