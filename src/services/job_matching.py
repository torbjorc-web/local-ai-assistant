def match_requirement(requirement: dict, candidate_profile: dict) -> dict:
    skill = requirement["skill"]
    required = requirement.get("required", False)
    minimum_years = requirement.get("minimum_years")

    skill_evidence = candidate_profile.get("skills", {}).get(skill)

    if minimum_years is not None:
        status = "unknown"
    elif skill_evidence and skill_evidence.get("status") == "documented":
        status = "matched"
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
    return {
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
