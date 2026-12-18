import html
import json
import re


def _find_job_postings(value):
    if isinstance(value, list):
        for item in value:
            yield from _find_job_postings(item)
        return

    if not isinstance(value, dict):
        return

    item_type = value.get("@type")
    if item_type == "JobPosting" or (
        isinstance(item_type, list)
        and "JobPosting" in item_type
    ):
        yield value

    for key in ("@graph", "script:ld+json"):
        if key in value:
            yield from _find_job_postings(value[key])

    for nested in value.values():
        if isinstance(nested, (dict, list)):
            yield from _find_job_postings(nested)


def _extract_json_ld_job_posting(text: str):
    for script_match in re.finditer(
        r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            payload = html.unescape(
                script_match.group(1).strip()
            )
            data = json.loads(payload)
        except (json.JSONDecodeError, AttributeError):
            continue

        job_posting = next(
            _find_job_postings(data),
            None,
        )
        if job_posting is not None:
            return job_posting

    return None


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


_NUMBER_WORDS = {
    "to": 2,
    "tre": 3,
    "fire": 4,
    "fem": 5,
    "seks": 6,
}


def _clean_skill(skill: str) -> str:
    # Drop optional extras and examples such as ", gjerne dbt".
    skill = re.split(
        r",\s*(?:gjerne|for\s+eksempel|som)\b",
        skill,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]

    return skill.strip().rstrip(".")


def _append_html_qualification(result: dict, item: str) -> None:
    result["required"].append(item)

    minimum_years = re.fullmatch(
        r"Minimum\s+(\d+|"
        + "|".join(_NUMBER_WORDS)
        + r")\s+års\s+(?:relevant\s+)?erfaring\s+med\s+(.+)",
        item,
        flags=re.IGNORECASE,
    )
    if minimum_years:
        years = minimum_years.group(1).lower()
        result["requirements"].append(
            {
                "skill": _clean_skill(minimum_years.group(2)),
                "minimum_years": (
                    int(years) if years.isdigit() else _NUMBER_WORDS[years]
                ),
                "required": True,
            }
        )
        return

    with_experience = re.fullmatch(
        r"(?:God\s+|Solid\s+|Praktisk\s+)?erfaring\s+(?:med|fra)\s+"
        r"(?:eller\s+kjennskap\s+til\s+)?(.+)"
        r"|Gode\s+ferdigheter\s+i\s+(.+)"
        r"|(?:God\s+)?(?:kjennskap\s+til|kunnskap\s+om)\s+(.+)",
        item,
        flags=re.IGNORECASE,
    )
    if with_experience:
        skill = next(group for group in with_experience.groups() if group)
        first, *rest = re.split(
            r"\s+og\s+gode\s+ferdigheter\s+i\s+",
            skill,
            flags=re.IGNORECASE,
        )
        for part in (first, *rest):
            result["requirements"].append(
                {
                    "skill": _clean_skill(part),
                    "required": True,
                }
            )
    elif item.upper() == "SQL":
        result["requirements"].append(
            {
                "skill": "SQL",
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

    job_posting = _extract_json_ld_job_posting(text)

    if job_posting:
        if result["position"] is None:
            title = job_posting.get("title")
            if isinstance(title, str) and title.strip():
                result["position"] = title.strip()

        if not result["required"]:
            description = job_posting.get("description")
            if isinstance(description, str) and description.strip():
                description = html.unescape(description)

                tasks_match = re.search(
                    r"<h[23][^>]*>\s*Arbeidsoppgaver\s*</h[23]>"
                    r"(.*?)(?:<h[23][^>]*>|$)",
                    description,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                if tasks_match:
                    tasks = [
                        " ".join(
                            html.unescape(re.sub(r"<[^>]+>", "", item)).split()
                        )
                        for item in re.findall(
                            r"<li[^>]*>(.*?)</li>",
                            tasks_match.group(1),
                            flags=re.IGNORECASE | re.DOTALL,
                        )
                    ]
                    if any(tasks):
                        result["work_tasks"] = [task for task in tasks if task]

                qualifications_match = re.search(
                    r"<h3[^>]*>\s*Kvalifikasjoner\s*</h3>"
                    r"(.*?)"
                    r"(?:<h3[^>]*>|$)",
                    description,
                    flags=re.IGNORECASE | re.DOTALL,
                )

                if qualifications_match:
                    qualifications = qualifications_match.group(1)
                    preferred_match = re.search(
                        r"I\s+tillegg\s+.{0,100}ønskelig"
                        r"|Det\s+er\s+(?:en\s+fordel|et\s+pluss)",
                        qualifications,
                        flags=re.IGNORECASE | re.DOTALL,
                    )
                    if preferred_match:
                        qualifications = qualifications[:preferred_match.start()]

                    for item_match in re.finditer(
                        r"<li[^>]*>(.*?)</li>",
                        qualifications,
                        flags=re.IGNORECASE | re.DOTALL,
                    ):
                        item = re.sub(
                            r"<[^>]+>",
                            "",
                            item_match.group(1),
                        )
                        item = html.unescape(item)
                        item = " ".join(item.split())
                        if item:
                            _append_html_qualification(result, item)

        if result["company"] is None:
            organization = job_posting.get("hiringOrganization")
            if isinstance(organization, dict):
                organization = organization.get("name")
            if isinstance(organization, str) and organization.strip():
                result["company"] = organization.strip()

        if result["location"] is None:
            job_location = job_posting.get("jobLocation")
            locations = (
                job_location
                if isinstance(job_location, list)
                else [job_location]
            )

            for location in locations:
                if isinstance(location, str) and location.strip():
                    result["location"] = location.strip()
                    break

                if isinstance(location, dict):
                    address = location.get("address")
                    if isinstance(address, dict):
                        address_locality = address.get("addressLocality")
                        if isinstance(address_locality, str) and address_locality.strip():
                            result["location"] = address_locality.strip()
                            break
                    elif isinstance(address, str) and address.strip():
                        result["location"] = address.strip()
                        break

        if result["deadline"] is None:
            valid_through = job_posting.get("validThrough")
            if isinstance(valid_through, str) and valid_through.strip():
                result["deadline"] = valid_through.strip()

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
        title_match = re.search(
            r"<title[^>]*>(.*?)</title>",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )

        if title_match:
            title = html.unescape(title_match.group(1))
            title = re.sub(
                r"\s*\|\s*FINN\.no\s*$",
                "",
                title,
                flags=re.IGNORECASE,
            ).strip()

            if title:
                result["position"] = title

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
            result.setdefault("work_tasks", []).append(task_text)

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
