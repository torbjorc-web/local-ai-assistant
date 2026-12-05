import re


def structure_job_advertisement(text: str) -> dict:
    result = {
        "position": None,
        "company": None,
        "location": None,
        "deadline": None,
        "required": [],
        "requirements": [],
        "preferred": [],
        "communication": [],
    }

    field_map = {
        "Stilling": "position",
        "Arbeidsgiver": "company",
        "Sted": "location",
        "Søknadsfrist": "deadline",
    }

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    for line in lines:
        for label, field in field_map.items():
            prefix = f"{label}:"
            if line.startswith(prefix):
                result[field] = line[len(prefix):].strip()

    in_qualifications = False
    in_work_tasks = False

    for line in lines:
        if line == "Arbeidsoppgaver:":
            in_work_tasks = True
            in_qualifications = False
            continue

        if line == "Kvalifikasjoner:":
            in_qualifications = True
            in_work_tasks = False
            continue

        if in_work_tasks and line.startswith("- "):
            task_text = line[2:].strip()
            normalized_task = task_text.lower()

            if (
                "veiledning" in normalized_task
                or "opplæring" in normalized_task
            ):
                result["communication"].append(task_text)

            continue

        if in_qualifications and line.startswith("- "):
            requirement_text = line[2:].strip()

            experience_range_match = re.match(
                r"Minimum (\d+)-(\d+) års erfaring med (.+)$",
                requirement_text,
                flags=re.IGNORECASE,
            )

            if experience_range_match:
                result["requirements"].append(
                    {
                        "skill": experience_range_match.group(3).strip(),
                        "minimum_years": int(experience_range_match.group(1)),
                        "maximum_years": int(experience_range_match.group(2)),
                        "required": True,
                    }
                )

            experience_match = re.match(
                r"Minimum (\d+) års erfaring med (.+)$",
                requirement_text,
                flags=re.IGNORECASE,
            )

            if experience_match:
                result["requirements"].append(
                    {
                        "skill": experience_match.group(2).strip(),
                        "minimum_years": int(experience_match.group(1)),
                        "required": True,
                    }
                )

            skill_match = re.match(
                r"Erfaring med (.+)$",
                requirement_text,
                flags=re.IGNORECASE,
            )

            if skill_match:
                result["requirements"].append(
                    {
                        "skill": skill_match.group(1).strip(),
                        "required": True,
                    }
                )

            result["required"].append(requirement_text)
            continue

        preferred_match = re.match(
            r"Det er ønskelig med (.+)\.$",
            line,
            flags=re.IGNORECASE,
        )
        if preferred_match:
            result["preferred"].append(
                preferred_match.group(1)
            )

    return result
