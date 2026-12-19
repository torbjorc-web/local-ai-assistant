from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree


WORD_NAMESPACE = {
    "w": (
        "http://schemas.openxmlformats.org/"
        "wordprocessingml/2006/main"
    ),
}

_SKILL_SECTION = re.compile(
    r"^\s*(?:technical\s+skills?|core\s+skills?|skills?|"
    r"kompetanse(?:områder)?|ferdigheter|teknologier)\s*:\s*(.*)$",
    re.IGNORECASE,
)
_SKILL_SEPARATOR = re.compile(
    r"\s*(?:[,;|•]|\band\b|\bog\b)\s*",
    re.IGNORECASE,
)
_NORWEGIAN_SKILL_SECTIONS = {
    "kjernekompetanse",
    "utvalgte prosjekter",
    "teknisk oversikt",
}
_NORWEGIAN_NON_SKILL_SECTIONS = {
    "arbeidserfaring",
    "utdanning",
    "språk",
    "referanser",
}
_PERSONAL_INFO_LABEL = re.compile(
    r"^(?:name|navn|e-?mail|email|phone|telefon|address|adresse|"
    r"contact|kontakt|private marker|profile marker)\b",
    re.IGNORECASE,
)
_NON_SKILL_CONTENT_LABEL = re.compile(
    r"^(?:description|beskrivelse|summary|oppsummering|"
    r"project description|prosjektbeskrivelse)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?]\s*$")
_CONTACT_DETAIL = re.compile(
    r"(?:"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
    r"|https?://\S+"
    r"|www\.\S+"
    r"|(?:[\w-]+\.)+[A-Za-z]{2,}/\S+"
    r"|(?<!\w)\+?\d[\d\s().-]{6,}\d(?!\w)"
    r")",
    re.IGNORECASE,
)
_EVIDENCE_CLAUSE = re.compile(
    r"(?<=[.!?;])\s+|\s+(?:men|but|however|derimot)\s+",
    re.IGNORECASE,
)
_NEGATED_EVIDENCE = re.compile(
    r"\b(?:ingen|ikke|uten|mangler|manglende|aldri|verken|hverken|"
    r"no|not|never|neither|without|lacks?)\b",
    re.IGNORECASE,
)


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


def discover_candidate_skills(cv_text: str) -> list[str]:
    skills = []
    seen = set()
    norwegian_section = None

    for line in cv_text.splitlines():
        if _CONTACT_DETAIL.search(line):
            continue

        section = _SKILL_SECTION.match(line)
        if section is not None:
            skill_text = section.group(1)
        else:
            heading = line.strip().rstrip(":").casefold()
            if heading in _NORWEGIAN_SKILL_SECTIONS:
                norwegian_section = heading
                continue

            if heading in _NORWEGIAN_NON_SKILL_SECTIONS:
                norwegian_section = None
                continue

            if norwegian_section is None:
                continue

            skill_text = line
            label = None
            if ":" in line:
                label, skill_text = line.split(":", 1)
                if _PERSONAL_INFO_LABEL.match(label.strip()):
                    norwegian_section = None
                    continue
                if _NON_SKILL_CONTENT_LABEL.match(label.strip()):
                    continue

            if norwegian_section == "utvalgte prosjekter":
                if len(_SKILL_SEPARATOR.split(skill_text)) == 1:
                    continue
                if (
                    label is None
                    and _SENTENCE_END.search(skill_text)
                    and not re.search(r"[,;|•]", skill_text)
                ):
                    continue

        for candidate in _SKILL_SEPARATOR.split(skill_text):
            skill = candidate.strip().strip(",;:").rstrip(".").strip()
            normalized = skill.casefold()
            if (
                not skill
                or normalized in seen
                or _CONTACT_DETAIL.search(skill)
            ):
                continue

            seen.add(normalized)
            skills.append(skill)

    return skills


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
        clauses = [
            clause for clause in _EVIDENCE_CLAUSE.split(line)
            if pattern.search(clause)
        ]
        if any(_NEGATED_EVIDENCE.search(clause) for clause in clauses):
            return None
        if clauses:
            matches.append(line.strip())

    if not matches:
        return None

    return {
        "skill": skill,
        "status": "documented",
        "evidence": matches,
    }


_ATOMIC_SLASH_TERMS = {"ci/cd", "tcp/ip"}


def split_compound_skill(skill: str) -> list[str]:
    parts = []

    for piece in re.split(
        r"\s+(?:og|and)\s+|\s*,\s*", skill, flags=re.IGNORECASE
    ):
        piece = piece.strip()

        if piece.casefold() in _ATOMIC_SLASH_TERMS:
            parts.append(piece)
        else:
            parts.extend(
                part.strip()
                for part in piece.split("/")
                if part.strip()
            )

    return parts


_CONNECTORS = {"og", "eller", "and", "or"}


def _is_skill_list_line(line: str) -> bool:
    """A "Label: item, item" line with short items, not a prose sentence."""
    if ":" not in line:
        return False

    items = re.split(r"[,;|•]", line.split(":", 1)[1])

    return (
        len(items) > 0
        and not _SENTENCE_END.search(line)
        and all(0 < len(item.split()) <= 4 for item in items)
    )


def _is_skill_component(
    fragment: str,
    evidence: dict,
    discovered: set[str],
) -> bool:
    """Accept a fragment split from a compound requirement as a skill only
    when it is a complete term backed by more than a prose word match."""
    words = fragment.casefold().split()

    if not words or words[0] in _CONNECTORS or words[-1] in _CONNECTORS:
        return False

    if fragment.casefold() in discovered:
        return True

    if any(
        classify_skill_evidence(line) != "mention" or _is_skill_list_line(line)
        for line in evidence["evidence"]
    ):
        return True

    # Product names such as "Power BI" or "SQL" have internal capitals.
    return any(char.isupper() for char in fragment[1:]) or any(
        char.isdigit() for char in fragment
    )


def build_candidate_profile(
    cv_text: str,
    skills: list[str],
) -> dict:
    profile = {
        "skills": {},
    }

    expanded_skills = list(skills)
    for skill in skills:
        parts = split_compound_skill(skill)
        if len(parts) > 1:
            expanded_skills.extend(parts)

    if any(
        skill.strip().lower() == "database og dataforvaltning"
        for skill in skills
    ):
        expanded_skills.extend(("database", "dataforvaltning"))

    original_skills = set(skills)
    discovered = {item.casefold() for item in discover_candidate_skills(cv_text)}

    for skill in dict.fromkeys(expanded_skills):
        evidence = find_skill_evidence(
            cv_text,
            skill,
        )

        if (
            evidence is not None
            and skill not in original_skills
            and not _is_skill_component(skill, evidence, discovered)
        ):
            evidence = None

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
