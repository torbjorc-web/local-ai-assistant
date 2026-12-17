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
