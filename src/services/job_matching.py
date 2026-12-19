import re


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


def _qualification_group_result(
    group: dict,
    status: str,
) -> dict:
    source_text = group.get("source_text", "") if isinstance(group, dict) else ""
    return {
        "skill": source_text,
        "status": "matched" if status == "VERIFIED" else "unknown",
        "required": bool(group.get("required")) if isinstance(group, dict) else False,
        "qualification_status": status,
    }


def match_qualification_group(
    group: dict,
    candidate_profile: dict,
    job_url: str | None,
    *,
    trusted_assessments: list[dict] | None = None,
    advertisement_id: str | None = None,
) -> dict:
    if not isinstance(group, dict) or not isinstance(candidate_profile, dict):
        return _qualification_group_result(group, "UNKNOWN")

    alternatives = group.get("alternatives")
    source_text = group.get("source_text")
    operator = group.get("operator")
    if (
        not isinstance(alternatives, list)
        or not alternatives
        or not isinstance(source_text, str)
        or not source_text.strip()
        or operator not in {"OR", "AND"}
        or not isinstance(job_url, str)
        or not job_url.strip()
    ):
        return _qualification_group_result(group, "UNKNOWN")

    group_advertisement_id = group.get("advertisement_id")
    expected_advertisement_id = (
        advertisement_id or group_advertisement_id or job_url
    )
    if (
        not isinstance(expected_advertisement_id, str)
        or not expected_advertisement_id.strip()
        or (
            group_advertisement_id is not None
            and group_advertisement_id != expected_advertisement_id
        )
    ):
        return _qualification_group_result(group, "UNKNOWN")

    current_evidence_version = candidate_profile.get(
        "qualification_evidence_version"
    )
    if (
        not isinstance(current_evidence_version, str)
        or not current_evidence_version.strip()
    ):
        return _qualification_group_result(group, "UNKNOWN")

    assessments = trusted_assessments
    if not isinstance(assessments, list):
        assessments = []

    statuses = []
    for alternative in alternatives:
        if not isinstance(alternative, dict):
            statuses.append("UNKNOWN")
            continue
        kind = alternative.get("type")
        if not isinstance(kind, str):
            statuses.append("UNKNOWN")
            continue
        evidence_key = {
            "education": "education_evidence",
            "experience": "experience_evidence",
        }.get(kind)
        if evidence_key is None:
            statuses.append("UNKNOWN")
            continue

        evidence_items = candidate_profile.get(evidence_key, [])
        if not isinstance(evidence_items, list):
            evidence_items = []
        evidence = {
            item["id"]: item for item in evidence_items
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        outcomes = set()
        for assessment in assessments:
            if not isinstance(assessment, dict):
                continue
            if (
                assessment.get("job_url") != job_url
                or assessment.get("advertisement_id")
                    != expected_advertisement_id
                or assessment.get("qualification_evidence_version")
                    != current_evidence_version
                or assessment.get("user_confirmed") is not True
                or assessment.get("source_text") != source_text
                or assessment.get("alternative_type") != kind
                or not isinstance(assessment.get("source"), str)
                or not assessment["source"].strip()
            ):
                continue
            if (
                assessment.get("status") == "CONTRADICTED"
                and assessment.get("scope") == "ENTIRE_ALTERNATIVE"
            ):
                outcomes.add("NOT_MET")
                continue
            evidence_id = assessment.get("evidence_id")
            item = evidence.get(evidence_id) if isinstance(evidence_id, str) else None
            if (
                assessment.get("status") != "VERIFIED"
                or assessment.get("relevance") != "VERIFIED"
                or (kind == "experience" and alternative.get("equivalence_required")
                    and assessment.get("equivalence") != "VERIFIED")
                or not item or item.get("status") != "VERIFIED"
                or not isinstance(item.get("source"), dict)
                or item["source"].get("type") != "cv"
                or type(item["source"].get("line")) is not int
                or item["source"]["line"] <= 0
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
    try:
        group_status = combine_qualification_statuses(operator, statuses)
    except (TypeError, ValueError):
        group_status = "UNKNOWN"
    return _qualification_group_result(group, group_status)


_GENERIC_REQUIREMENT_TERMS = {
    "and", "or", "og", "eller", "relevant", "relevante",
    "qualification", "qualifications", "kvalifikasjon", "kvalifikasjoner",
    "experience", "erfaring", "arbeidserfaring", "utdanning", "education",
    "degree", "grad", "tilsvarende", "equivalent", "minimum", "krav",
    "required", "higher", "høyere", "med", "i", "har",
}


def _requirement_terms(text: str) -> set[str]:
    return {
        term.strip(".-")
        for term in re.findall(r"[\w+#.-]+", text.casefold())
        if term.strip(".-") not in _GENERIC_REQUIREMENT_TERMS
        and term.strip(".-")
    }


def _evidence_matches_requirement(
    requirement_terms: set[str],
    evidence_text: str,
) -> bool:
    if not requirement_terms:
        return True
    evidence_terms = _requirement_terms(evidence_text)
    return any(
        required == available
        or (
            len(required) >= 5
            and (
                available.startswith(required)
                or required.startswith(available)
            )
        )
        for required in requirement_terms
        for available in evidence_terms
    )


def suggest_qualification_evidence(
    group: dict,
    candidate_profile: dict,
    *,
    job_url: str,
    advertisement_id: str,
) -> list[dict]:
    if (
        not isinstance(group, dict)
        or not isinstance(candidate_profile, dict)
        or not isinstance(job_url, str)
        or not job_url.strip()
        or not isinstance(advertisement_id, str)
        or not advertisement_id.strip()
        or not isinstance(group.get("source_text"), str)
        or not group["source_text"].strip()
        or (
            group.get("advertisement_id") is not None
            and group.get("advertisement_id") != advertisement_id
        )
        or not isinstance(
            candidate_profile.get("qualification_evidence_version"), str
        )
        or not candidate_profile["qualification_evidence_version"].strip()
    ):
        return []

    requirement_terms = _requirement_terms(group["source_text"])

    suggestions = []
    evidence_sources = {
        "education": ("education_evidence", "EDUCATION"),
        "experience": ("experience_evidence", "WORK"),
    }
    alternatives = group.get("alternatives")
    if not isinstance(alternatives, list):
        return []

    for alternative in alternatives:
        if not isinstance(alternative, dict):
            continue
        kind = alternative.get("type")
        if not isinstance(kind, str):
            continue
        evidence_config = evidence_sources.get(kind)
        if evidence_config is None:
            continue
        evidence_key, expected_context = evidence_config
        items = candidate_profile.get(evidence_key, [])
        if not isinstance(items, list):
            continue

        for item in items:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or item.get("status") == "CONTRADICTED"
                or not isinstance(item.get("source"), dict)
                or item["source"].get("type") != "cv"
                or type(item["source"].get("line")) is not int
                or item["source"]["line"] <= 0
            ):
                continue
            if kind == "experience" and item.get("context") != expected_context:
                continue

            evidence_text = (
                " ".join(
                    str(item.get(field) or "")
                    for field in ("degree_title", "field")
                )
                if kind == "education"
                else str(item.get("area") or "")
            )
            if not _evidence_matches_requirement(
                requirement_terms,
                evidence_text,
            ):
                continue

            suggestions.append({
                "job_url": job_url,
                "advertisement_id": advertisement_id,
                "source_text": group["source_text"],
                "alternative_type": kind,
                "evidence_type": expected_context,
                "evidence_id": item["id"],
                "evidence_status": item.get("status"),
                "match_basis": (
                    "term_overlap" if requirement_terms
                    else "alternative_type_only"
                ),
                "source": dict(item["source"]),
                "qualification_evidence_version": (
                    candidate_profile["qualification_evidence_version"]
                ),
            })

    return suggestions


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
