from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree


WORD_NAMESPACE = {
    "w": (
        "http://schemas.openxmlformats.org/"
        "wordprocessingml/2006/main"
    ),
}


def read_cv_text(cv_path: Path) -> str:
    with zipfile.ZipFile(cv_path) as archive:
        document_xml = archive.read(
            "word/document.xml"
        )

    root = ElementTree.fromstring(document_xml)

    paragraphs = []

    for paragraph in root.findall(".//w:p", WORD_NAMESPACE):
        text_parts = [
            node.text or ""
            for node in paragraph.findall(
                ".//w:t",
                WORD_NAMESPACE,
            )
        ]

        paragraph_text = "".join(text_parts)

        if paragraph_text:
            paragraphs.append(paragraph_text)

    return "\n".join(paragraphs)


def find_skill_evidence(
    cv_text: str,
    skill: str,
):
    import re

    pattern = re.compile(
        rf"(?<!\w){re.escape(skill)}(?!\w)",
        re.IGNORECASE,
    )

    matches = []

    for line in cv_text.splitlines():
        if pattern.search(line):
            matches.append(line.strip())

    if not matches:
        return None

    return {
        "skill": skill,
        "status": "documented",
        "evidence": matches,
    }


def build_candidate_profile(
    cv_text: str,
    skills: list[str],
) -> dict:
    profile = {
        "skills": {},
    }

    expanded_skills = list(skills)
    if any(
        skill.strip().lower() == "database og dataforvaltning"
        for skill in skills
    ):
        expanded_skills.extend(("database", "dataforvaltning"))

    for skill in dict.fromkeys(expanded_skills):
        evidence = find_skill_evidence(
            cv_text,
            skill,
        )

        if evidence is None and skill == "database":
            evidence = find_skill_evidence(cv_text, "databaser")

        if evidence is None:
            profile["skills"][skill] = {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            }
        else:
            evidence_lines = evidence["evidence"]

            profile["skills"][skill] = {
                "status": "documented",
                "evidence": evidence_lines,
                "evidence_types": [
                    classify_skill_evidence(line)
                    for line in evidence_lines
                ],
            }

    return profile

def classify_skill_evidence(
    evidence: str,
) -> str:
    normalized = evidence.strip().lower()

    if normalized.startswith("prosjekt:"):
        return "project"

    if "opplæring" in normalized:
        return "training"

    if normalized.startswith("data og bi:"):
        return "competence"

    return "mention"



def match_job_requirements(
    candidate_profile: dict,
    requirements: list[str],
) -> dict:
    matched = []
    unknown = []

    skills = candidate_profile["skills"]

    for requirement in requirements:
        skill = skills.get(requirement)

        if (
            skill is not None
            and skill["status"] == "documented"
        ):
            matched.append(requirement)
        else:
            unknown.append(requirement)

    return {
        "matched": matched,
        "unknown": unknown,
    }
