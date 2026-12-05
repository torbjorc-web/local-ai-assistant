import re


def _append_english_experience_requirement(
    result: dict,
    requirement_text: str,
) -> None:
    experience_match = re.match(
        r"Minimum (\d+) years? of experience as an? (.+)$",
        requirement_text,
        flags=re.IGNORECASE,
    )

    if experience_match:
        result["requirements"].append(
            {
                "skill": experience_match.group(2).strip(),
                "minimum_years": int(
                    experience_match.group(1)
                ),
                "required": True,
            }
        )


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

    if result["position"] is None:
        in_job_details = False

        for index, line in enumerate(lines[:-1]):
            if line == 'container "Jobbdetaljer"':
                in_job_details = True
                continue

            if in_job_details and line == "heading":
                next_line = lines[index + 1]

                match = re.fullmatch(
                    r'text "(.+)"',
                    next_line,
                )

                if match:
                    result["position"] = match.group(1)
                    break

    if result["company"] is None:
        in_job_details = False
        company_anchor_found = False

        for line in lines:
            if line == 'container "Jobbdetaljer"':
                in_job_details = True
                continue

            if (
                in_job_details
                and line.startswith("anchor ")
                and " logo" in line
            ):
                company_anchor_found = True
                continue

            if company_anchor_found:
                match = re.fullmatch(
                    r'text "(.+)"',
                    line,
                )

                if match:
                    result["company"] = match.group(1)
                    break

    if result["location"] is None and result["position"] is not None:
        position_found = False
        job_details_values = []

        for line in lines:
            if line == f'text "{result["position"]}"':
                position_found = True
                continue

            if not position_found:
                continue

            if line == "unordered_list":
                break

            match = re.fullmatch(
                r'text "(.+)"',
                line,
            )

            if match:
                value = match.group(1)

                if value != "∙":
                    job_details_values.append(value)

        if job_details_values:
            result["location"] = job_details_values[-1]

    if result["deadline"] is None:
        deadline_found = False
        deadline_parts = []

        for line in lines:
            if line == 'text "Søknadsfrist"':
                deadline_found = True
                continue

            if not deadline_found:
                continue

            match = re.fullmatch(
                r'text "(.+)"',
                line,
            )

            if match:
                deadline_parts.append(
                    match.group(1)
                )

                if len(deadline_parts) == 2:
                    break

        if deadline_parts:
            result["deadline"] = "".join(
                deadline_parts
            )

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

            _append_english_experience_requirement(
                result,
                requirement_text,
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

    if not result["required"]:
        in_qualifications = False
        qualification_item = False

        for line in lines:
            if line == 'text "Kvalifikasjoner"':
                in_qualifications = True
                continue

            if not in_qualifications:
                continue

            if line == "heading":
                break

            if line == "list_item":
                qualification_item = True
                continue

            if qualification_item:
                match = re.fullmatch(
                    r'text "(.+)"',
                    line,
                )

                if match:
                    requirement_text = match.group(1)
                    result["required"].append(
                        requirement_text
                    )
                    _append_english_experience_requirement(
                        result,
                        requirement_text,
                    )
                    qualification_item = False

    return result
