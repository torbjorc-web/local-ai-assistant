import html
import json
import re
from html.parser import HTMLParser


_NEW_GRADUATES = re.compile(
    r"Nyutdannede\s+(?:kan|oppfordres\s+til\s+å)\s+søke[.!]?",
    re.IGNORECASE,
)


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


class _NavJobAdvertisementHTMLParser(HTMLParser):
    _HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    _IGNORED_TAGS = {"script", "style", "template", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.visible_parts = []
        self.work_tasks = []
        self.qualification_sections = []
        self.other_sections = []
        self.current_other_section = None
        self.other_section_list_owner = None
        self.personal_attribute_sections = []
        self.current_section = None
        self.current_qualification = None
        self.qualification_heading_level = None
        self.current_personal_attributes = None
        self.heading_tag = None
        self.heading_parts = []
        self.block_stack = []
        self.list_stack = []
        self.list_context_stack = []
        self.ignored_stack = []
        self.in_related_listings = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.ignored_stack:
            if tag in self._IGNORED_TAGS:
                self.ignored_stack.append(tag)
            return
        if tag in self._IGNORED_TAGS:
            self.ignored_stack.append(tag)
            return
        if self.in_related_listings:
            return

        if self.current_other_section is not None and tag in {"p", "dt", "dd", "li"}:
            self.current_other_section["parts"].append("\n")
        if tag in self._HEADING_TAGS:
            if not self.list_stack or self.list_stack[-1]["section"] == "qualifications":
                self.current_other_section = None
                self.other_section_list_owner = None
            self.heading_tag = tag
            self.heading_parts = []
            if self.list_stack and self.list_stack[-1]["section"] == "qualifications":
                self.list_stack[-1]["parts"].append("\n")
                self.list_stack[-1]["direct_parts"].append("\n")
        elif tag in {"p", "dt", "dd"}:
            self.block_stack.append({
                "tag": tag, "parts": [], "section": self.current_section,
            })
        elif tag in {"ul", "ol"}:
            context = ""
            if self.list_stack and self.current_section == "qualifications":
                parent = self.list_stack[-1]
                context = " ".join([parent["context"], *parent["direct_parts"]])
            elif not self.list_stack and self.current_section == "qualifications":
                context = " ".join(self.current_qualification["pending_context"])
                self.current_qualification["pending_context"] = []
            self.list_context_stack.append(context)
        elif tag == "li":
            self.visible_parts.append("\n")
            context = self.list_context_stack[-1] if self.list_context_stack else ""
            if (
                not self.list_context_stack
                and not self.list_stack
                and self.current_section == "qualifications"
            ):
                context = " ".join(
                    self.current_qualification["pending_context"]
                )
                self.current_qualification["pending_context"] = []
            self.list_stack.append({
                "parts": [],
                "direct_parts": [],
                "children": [],
                "section": self.current_section,
                "context": context,
                "qualification_section": self.current_qualification,
                "personal_section": self.current_personal_attributes,
            })

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.ignored_stack:
            for index in range(len(self.ignored_stack) - 1, -1, -1):
                if self.ignored_stack[index] == tag:
                    del self.ignored_stack[index:]
                    break
            return

        if self.current_other_section is not None and tag in {"p", "dt", "dd", "li"}:
            self.current_other_section["parts"].append("\n")
        if tag in self._HEADING_TAGS and self.heading_tag == tag:
            if self.list_stack:
                if self.list_stack[-1]["section"] == "qualifications":
                    list_item = self.list_stack[-1]
                    heading = " ".join(self.heading_parts).strip(" :")
                    heading_context = _qualification_heading_context(heading)
                    if heading_context is not None:
                        parent = (
                            self.list_stack[-2] if len(self.list_stack) > 1 else None
                        )
                        self._record_list_item(list_item, parent)
                        list_item["parts"].clear()
                        list_item["direct_parts"].clear()
                        list_item["children"].clear()
                        list_item["context"] += (
                            " vi søker deg som har" if heading_context
                            else " det er ønskelig"
                        )
                    elif heading and (
                        _qualification_required(heading, None) is not None
                        or _conditional_role_requirement(heading)
                        or _conditional_security_requirement(heading)
                    ):
                        for parts in (list_item["parts"], list_item["direct_parts"]):
                            parts.extend([heading, "\n"])
                    elif heading:
                        self._start_other_section(
                            heading, qualification_subheading=True, owner=list_item
                        )
            else:
                self._set_heading(" ".join(self.heading_parts), tag)
            self.heading_tag = None
            self.heading_parts = []
            self.visible_parts.append("\n")
            return

        if tag == "li" and self.list_stack:
            list_item = self.list_stack.pop()
            if self.other_section_list_owner is list_item:
                self.current_other_section = None
                self.other_section_list_owner = None
            self.visible_parts.append("\n")
            parent = self.list_stack[-1] if self.list_stack else None
            self._record_list_item(list_item, parent)
            return

        if tag in {"ul", "ol"} and self.list_context_stack:
            self.list_context_stack.pop()
            return

        if tag in {"p", "dt", "dd"}:
            self.visible_parts.append("\n")
            for index in range(len(self.block_stack) - 1, -1, -1):
                if self.block_stack[index]["tag"] == tag:
                    block = self.block_stack.pop(index)
                    text = " ".join(block["parts"]).strip()
                    if text:
                        self.blocks.append(text)
                        if (
                            tag == "p"
                            and self.current_section == "qualifications"
                            and not self.list_stack
                        ):
                            self.current_qualification["pending_context"].append(
                                text
                            )
                        elif (
                            tag == "p"
                            and self.current_section == "personal_attributes"
                            and not self.list_stack
                        ):
                            self.current_personal_attributes["items"].append(text)
                    break

    def handle_data(self, data):
        if self.ignored_stack or self.in_related_listings:
            return
        text = " ".join(data.split())
        if not text:
            return
        self.visible_parts.append(text)
        if self.heading_tag:
            self.heading_parts.append(text)
        elif self.current_other_section is not None:
            self.current_other_section["parts"].append(text)
        if self.block_stack:
            self.block_stack[-1]["parts"].append(text)
        if self.list_stack and not (
            self.heading_tag and self.list_stack[-1]["section"] == "qualifications"
        ):
            self.list_stack[-1]["parts"].append(text)
            self.list_stack[-1]["direct_parts"].append(text)
        elif (
            self.current_section == "qualifications"
            and not self.heading_tag
            and not self.block_stack
        ):
            self.current_qualification["pending_context"].append(text)

    def _record_list_item(self, list_item, parent):
        items = [
            item.strip()
            for item in " ".join(list_item["parts"]).split("\n")
            if item.strip()
        ]
        if list_item["section"] == "qualifications" and list_item["children"]:
            direct_items = [
                item.strip()
                for item in " ".join(list_item["direct_parts"]).split("\n")
                if item.strip()
            ]
            default = _qualification_context(
                list_item["qualification_section"]["heading"], None
            )
            context = _qualification_context(list_item["context"], default)
            direct_statuses = {
                _qualification_required(item, context) for item in direct_items
            }
            if any(
                _qualification_required(
                    child, _qualification_context(child_context, default)
                ) not in direct_statuses
                for child, child_context in list_item["children"]
            ):
                items = direct_items
        for item in items:
            if parent:
                parent["parts"].append(item)
                if list_item["section"] != "qualifications":
                    continue
                parent["children"].append((item, list_item["context"]))
            if list_item["section"] == "tasks":
                self.work_tasks.append(item)
            elif list_item["section"] == "qualifications":
                list_item["qualification_section"]["items"].append(
                    (item, list_item["context"])
                )
            elif list_item["section"] == "personal_attributes":
                list_item["personal_section"]["items"].append(item)

    def _set_heading(self, heading, tag):
        heading = " ".join(heading.split()).strip(" :")
        normalized = heading.casefold()
        level = int(tag[1])
        is_qualification_subheading = (
            self.current_section == "qualifications"
            and self.qualification_heading_level is not None
            and level > self.qualification_heading_level
        )
        unknown_qualification_subheading = False
        if normalized == "lignende annonser":
            self.in_related_listings = True
            self.current_section = None
            self.current_qualification = None
            self.current_personal_attributes = None
        elif re.fullmatch(r"arbeidsoppgaver|arbeidsoppgåver", normalized):
            self.current_section = "tasks"
            self.current_qualification = None
            self.current_personal_attributes = None
        elif re.fullmatch(
            r"(?:personlige\s+egenskaper|personlege\s+eigenskapar)",
            normalized,
        ):
            self.current_section = "personal_attributes"
            self.current_qualification = None
            self.current_personal_attributes = {
                "heading": heading,
                "items": [],
            }
            self.personal_attribute_sections.append(
                self.current_personal_attributes
            )
        elif (
            re.search(r"kvalifikasjon|kompetanse", normalized)
            or _qualification_heading_context(heading) is not None
        ):
            self.current_section = "qualifications"
            self.current_personal_attributes = None
            if not is_qualification_subheading:
                self.qualification_heading_level = level
            self.current_qualification = {
                "heading": heading,
                "items": [],
                "pending_context": [],
            }
            self.qualification_sections.append(self.current_qualification)
        elif is_qualification_subheading:
            if (
                _qualification_required(heading, None) is not None
                or _conditional_role_requirement(heading)
                or _conditional_security_requirement(heading)
            ):
                self.current_qualification["items"].append((heading, ""))
            elif heading:
                unknown_qualification_subheading = True
        else:
            self.current_section = None
            self.current_qualification = None
            self.current_personal_attributes = None

        if unknown_qualification_subheading:
            self._start_other_section(heading, qualification_subheading=True)
        elif self.current_section in (None, "tasks") and not self.in_related_listings:
            self._start_other_section(
                heading,
                document_title=(
                    tag == "h1" and not self.other_sections
                    and not self.qualification_sections
                ),
            )
        else:
            self.current_other_section = None

    def _start_other_section(
        self, heading, *, qualification_subheading=False, owner=None,
        document_title=False,
    ):
        self.current_other_section = {
            "section": heading,
            "parts": [],
            "qualification_subheading": qualification_subheading,
            "document_title": document_title,
        }
        self.other_sections.append(self.current_other_section)
        self.other_section_list_owner = owner

    def _value_after(self, labels):
        for index, value in enumerate(self.blocks[:-1]):
            if value.casefold().rstrip(":") in labels:
                return self.blocks[index + 1]
        return None

    def result(self):
        visible_text = " ".join(self.visible_parts)
        uncertain_sections = []
        uncertain_qualification_headings = []
        for section in self.other_sections:
            heading = section["section"]
            text = " ".join(section["parts"]).strip()
            if _nav_section_may_contain_requirements(
                heading, text, allow_title_metadata=section["document_title"]
            ) or (
                _nav_section_may_contain_requirements(
                    "", heading, unknown_is_uncertain=False
                )
                and (not text or _affirmative_qualification_clauses(text))
            ):
                uncertain_sections.append({"section": heading, "text": text or heading})
                if section["qualification_subheading"]:
                    uncertain_qualification_headings.append(heading)
        incomplete_qualifications = (
            any(item["section"] == "qualifications" for item in self.list_stack)
            or any(block["section"] == "qualifications" for block in self.block_stack)
            or bool(
                self.list_context_stack and self.current_section == "qualifications"
            )
            or bool(
                self.heading_tag
                and (
                    self.current_section == "qualifications"
                    or re.search(
                        r"kvalifikasjon|kompetanse",
                        " ".join(self.heading_parts), re.IGNORECASE,
                    )
                )
            )
        )
        deadline = self._value_after({"søknadsfrist"})
        if deadline is None:
            match = re.search(
                r"\bsøk\s+senest\s+(.+?)"
                r"(?=\s+(?:gå\s+til\s+søknad|arbeidsoppgaver|"
                r"kvalifikasjoner)\b|$)",
                visible_text,
                flags=re.IGNORECASE,
            )
            if match:
                deadline = match.group(1).strip(" .:")

        if (
            not self.work_tasks
            and not self.qualification_sections
            and not self.personal_attribute_sections
            and not incomplete_qualifications
            and not uncertain_sections
        ):
            return None

        position = self._value_after({"stillingstittel", "stilling"})
        company = self._value_after({"arbeidsgiver"})
        location = self._value_after({"sted"})
        if position:
            title_index = next(
                (
                    index for index, value in enumerate(self.blocks)
                    if value.casefold().rstrip(":")
                    in {"stillingstittel", "stilling"}
                ),
                None,
            )
            if title_index is not None and title_index >= 2:
                company = company or self.blocks[title_index - 2]
                location = location or self.blocks[title_index - 1]

        return {
            "position": position,
            "company": company,
            "location": location,
            "deadline": deadline,
            "work_tasks": self.work_tasks,
            "qualification_sections": self.qualification_sections,
            "uncertain_qualification_headings": uncertain_qualification_headings,
            "requirements_coverage_uncertain": uncertain_sections,
            "personal_attribute_sections": self.personal_attribute_sections,
            "visible_text": visible_text,
            "incomplete_qualifications": incomplete_qualifications,
        }


def _extract_nav_html_advertisement(text: str, *, allow_fragment: bool = False) -> dict | None:
    parser = _NavJobAdvertisementHTMLParser()
    parser.feed(text)
    parser.close()
    result = parser.result()
    if not result or (
        not allow_fragment and (not result["position"] or not result["company"])
    ):
        return None
    return result


def _append_english_experience_requirement(
    result: dict,
    requirement_text: str,
) -> None:
    if re.search(_NEGATED_QUALIFICATION, requirement_text, re.IGNORECASE):
        return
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


def _append_html_qualification(
    result: dict, item: str, *, allow_competence: bool = False
) -> None:
    result["required"].append(item)

    if re.search(_NEGATED_QUALIFICATION, item, re.IGNORECASE) or re.search(
        r"\b(?:kreves|er\s+(?:nødvendig|påkrevd))\s*[.!]?$", item, re.IGNORECASE
    ):
        return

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
        r"|(?:God\s+)?(?:kjennskap\s+til|kunnskap\s+om)\s+(.+)"
        + (r"|(?:God\s+)?kompetanse\s+på\s+(.+)" if allow_competence else ""),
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


_REQUIRED_QUALIFICATION = (
    r"\b(?:må|kreves|krever|krav\s+(?:om|til)|forutsetter|påkrevd"
    r"|er\s+(?:et\s+(?:absolutt\s+)?krav|obligatorisk)"
    r"|(?:du|søker(?:en)?)\s+skal\s+(?:ikke\s+(?:bare|kun)\s+)?"
    r"(?:beherske|kunne|ha)"
    r"|vi\s+søker\s+deg\s+som\s+har|vi\s+ser\s+etter\s+deg\s+som"
    r"|er\s+nødvendig)\b"
    r"|^\s*(?:minimum|minst)\s+(?:\d+|[a-zæøå]+)\s+års?\b"
)
_PREFERRED_QUALIFICATION = (
    r"\b(?:det\s+vil\s+være\s+positivt|det\s+er\s+(?:også\s+)?"
    r"(?:en\s+fordel|et\s+pluss|ønskelig|positivt)"
    r"|(?:ønskelige?|ønskede)\s+kvalifikasjoner|ønskelig\s+(?:med|at)"
    r"|vi\s+ser\s+gjerne|er\s+ønskelig|(?:er|være)\s+en\s+fordel"
    r"|i\s+tillegg\s+.{0,100}?ønskelig)\b"
    r"|^\s*gjerne\b"
)
_NEGATED_QUALIFICATION = (
    r"\b(?:ingen\s+(?:erfaring|krav)|ikke\s+(?:(?:et|noe|noen)\s+)?"
    r"(?:absolutt\s+)?krav|ikke\s+obligatorisk"
    r"|(?:må|skal|trenger|kreves|krever|forutsetter)\s+ikke"
    r"(?!\s+(?:bare|kun)\b)"
    r"|er\s+ikke\s+nødvendig|ikke\s+påkrevd)\b"
    r"|(?:^|\bmen\s+)ikke\s+(?!(?:bare|kun|nødvendigvis)\b)\S+"
)
_UNCERTAIN_QUALIFICATION = (
    r"\b(?:ikke\s+nødvendigvis|ikke\s+alltid\s+påkrevd"
    r"|kan\s+være\s+påkrevd|kan\s+kreve\s+sikkerhetsklarering"
    r"|kan\s+bli\s+krav\s+om\s+sikkerhetsklarering"
    r"|kan\s+(?:på\s+et\s+senere\s+tidspunkt\s+)?bli\s+underlagt\s+krav\s+om\s+sikkerhetsklarering"
    r"|må\s+(?:derfor\s+)?være\s+innstilt\s+på\s+å\s+kunne\s+klareres"
    r"|sikkerhetsklarering\s+kan\s+kreves)\b"
)


def _affirmative_qualification_clauses(item: str) -> list[str]:
    clauses = re.split(
        r"(?<=[.!?;])\s+|\s+men\s+"
        r"|\s+og\s+(?=(?:du|søker(?:en)?|man|det|stillingen|må)\b)",
        item, flags=re.IGNORECASE,
    )
    return [
        clause for clause in clauses
        if not re.search(_NEGATED_QUALIFICATION, clause, re.IGNORECASE)
    ]


def _qualification_heading_context(heading: str) -> bool | None:
    if re.fullmatch(
        r"(?:(?:(?:minimums|tilleggs|hoved|grunn)?krav"
        r"|(?:absolutte?|obligatoriske?|nødvendige)\s+krav)"
        r"(?:\s+(?:til|for)\s+"
        r"(?:stillingen|rollen|søker(?:en)?|kandidaten|kvalifikasjoner))?"
        r"|påkrevd|obligatorisk(?:e)?(?:\s+kvalifikasjoner)?)",
        heading, re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"(?:(?:det\s+er(?:\s+også)?\s+)?ønskelig(?:e)?|ønskede)"
        r"(?:\s+(?:med|at|kvalifikasjoner))?",
        heading, re.IGNORECASE,
    ):
        return False
    return None


def _qualification_context(text: str, default: bool | None) -> bool | None:
    heading_context = _qualification_heading_context(text.strip(" :"))
    if heading_context is not None:
        return heading_context
    markers = sorted(
        [(marker.start(), True) for marker in re.finditer(
            _REQUIRED_QUALIFICATION, text, re.IGNORECASE
        )]
        + [(marker.start(), False) for marker in re.finditer(
            _PREFERRED_QUALIFICATION, text, re.IGNORECASE
        )]
    )
    return markers[-1][1] if markers else default


def _qualification_required(item: str, context: bool | None) -> bool | None:
    affirmative = " ".join(_affirmative_qualification_clauses(item))
    if not affirmative:
        return None
    if re.search(_UNCERTAIN_QUALIFICATION, affirmative, re.IGNORECASE):
        return None
    if re.search(_REQUIRED_QUALIFICATION, affirmative, re.IGNORECASE):
        return True
    if re.search(_PREFERRED_QUALIFICATION, affirmative, re.IGNORECASE):
        return False
    if re.search(r"\bbør\b", affirmative, re.IGNORECASE):
        return None
    return context


def _nav_section_may_contain_requirements(
    heading: str, text: str, *, unknown_is_uncertain: bool = True,
    allow_title_metadata: bool = False,
) -> bool:
    if not any(character.isalnum() for character in text):
        return False
    informational_heading = re.fullmatch(
        r"om\s+oss|vi\s+tilbyr|arbeidsoppgaver|arbeidsoppgåver|"
        r"kontaktinformasjon|praktisk\s+informasjon",
        heading, re.IGNORECASE,
    )
    metadata_items = [line.strip() for line in text.splitlines() if line.strip()]
    metadata_labels = {"stillingstittel", "stilling", "arbeidsgiver", "sted", "søknadsfrist"}
    metadata_only = bool(metadata_items)
    index = 0
    while metadata_only and index < len(metadata_items):
        if re.fullmatch(
            r"søk\s+senest\s+(?:(?:mandag|tirsdag|onsdag|torsdag|fredag|"
            r"lørdag|søndag)\s+)?(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\s*"
            r"(?:\d{1,2}\.\s*\d{2,4}|[a-zæøå]+(?:\s+\d{4})?))\.?",
            metadata_items[index], re.IGNORECASE,
        ):
            index += 1
        elif (
            metadata_items[index].casefold().rstrip(":") in metadata_labels
            and index + 1 < len(metadata_items)
        ):
            index += 2
        else:
            metadata_only = False
    if (
        unknown_is_uncertain and not informational_heading
        and not (allow_title_metadata and metadata_only)
    ):
        return True
    clauses = [
        clause
        for line in text.splitlines()
        for clause in _affirmative_qualification_clauses(line)
        if clause.strip() and _qualification_required(clause, None) is not False
    ]
    if not clauses:
        return False
    return bool(
        re.search(r"krav|betingelse|forutsetning", heading, re.IGNORECASE)
    ) or any(
        re.search(
            r"\b(?:sikkerhetsklarering|sikkerhetsklareres|sikkerhetsklarert|"
            r"klareres|politiattest)\b",
            clause, re.IGNORECASE,
        )
        or (
            re.search(
                r"\b(?:erfaring|utdanning|kompetanse|sertifisering|"
                r"førerkort|statsborgerskap|språk|autorisasjon|sertifikat|"
                r"arbeidstillatelse|godkjenning|fagbrev|vitnemål)\b",
                clause, re.IGNORECASE,
            )
            and (
                not informational_heading
                or _qualification_required(clause, None) is True
            )
        )
        or (
            not informational_heading
            and _qualification_required(clause, None) is True
        )
        or (
            _qualification_required(clause, None) is True
            and re.search(
                r"\b(?:må|skal)\s+(?:kunne|ha|være|beherske|dokumentere|"
                r"fremlegge|oppfylle|bestå|arbeide|jobbe)\b",
                clause, re.IGNORECASE,
            )
        )
        for clause in clauses
    )


def _conditional_role_requirement(item: str) -> dict | None:
    years_pattern = "|".join(
        re.escape(word) for word in sorted(_NUMBER_WORDS, key=len, reverse=True)
    )
    match = re.fullmatch(
        r"(?:For|Ved)\s+innplassering\s+som\s+(?P<level>seniorrådgiver)\s+"
        r"(?:kreves(?:\s+det)?|krever|må\s+(?:du|søker(?:en)?)\s+ha)\s+"
        r"(?:minimum|minst)\s+"
        rf"(?P<years>\d+|{years_pattern})\s+års?\s+"
        r"relevant\s+arbeidserfaring[.!]?",
        item,
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    years = match.group("years").casefold()
    return {
        "skill": "relevant arbeidserfaring",
        "minimum_years": int(years) if years.isdigit() else _NUMBER_WORDS[years],
        "required": True,
        "conditional_requirement": True,
        "applies_to_role_level": match.group("level").casefold(),
    }


def _conditional_security_requirement(item: str) -> dict | None:
    if re.search(_NEGATED_QUALIFICATION, item, re.IGNORECASE):
        return None
    clearance_reference = re.search(
        r"\b(?:sikkerhetsklarering|klareres)\b", item, re.IGNORECASE
    )
    explicit_future_condition = re.search(
        r"\bpå\s+et\s+senere\s+tidspunkt\b"
        r"|\bvære\s+innstilt\s+på\s+å\s+kunne\s+klareres\b",
        item,
        re.IGNORECASE,
    )
    if not clearance_reference or not explicit_future_condition:
        return None
    return {
        "skill": "sikkerhetsklarering",
        "required": True,
        "conditional_requirement": True,
    }


def _education_experience_group(item: str) -> dict | None:
    basic = re.fullmatch(
        r"Relevant\s+(?:høyere\s+)?utdanning\s+(eller|og)\s+"
        r"(tilsvarende\s+)?(?:relevant\s+)?erfaring\.?",
        item, re.IGNORECASE,
    )
    compensating = re.fullmatch(
        r"Bachelor\s+innen\s+IT,\s*informatikk\s+eller\s+tilsvarende\.\s+"
        r"Relevant\s+erfaring\s+kan\s+kompensere\s+for\s+"
        r"manglende\s+formell\s+utdanning\.?",
        item, re.IGNORECASE,
    )
    higher_education_compensating = re.fullmatch(
        r"Relevant\s+(?:høyere\s+)?utdanning"
        r"(?:,\s*minimum\s+bachelorgrad)?\.\s+"
        r"(?:Lang\s+(?:og\s+)?)?relevant\s+"
        r"(?:arbeids)?erfaring\s+kan\s+kompensere\s+for\s+"
        r"utdanningskravet\.?",
        item,
        re.IGNORECASE,
    )
    if not basic and not compensating and not higher_education_compensating:
        return None
    operator = "AND" if basic and basic.group(1).casefold() == "og" else "OR"
    return {
        "operator": operator,
        "required": True,
        "alternatives": [
            {"type": "education"},
            {"type": "experience", "equivalence_required": bool(
                compensating or higher_education_compensating
                or (basic and basic.group(2))
            )},
        ],
        "source_text": item,
    }


def _qualification_clauses(item: str, context: bool | None):
    if _education_experience_group(item):
        yield item, _qualification_required(item, context)
        return
    conditional = (
        _conditional_role_requirement(item)
        or _conditional_security_requirement(item)
    )
    if conditional:
        yield item, None
        return
    clauses = re.split(
        r"(?<=[.!?;])\s+|\s+men\s+"
        r"|\s+og\s+(?=(?:du|søker(?:en)?|man|det|stillingen|må)\b)"
        r"|\s+og\s+(?=(?:erfaring|kjennskap|kunnskap)\s+"
        r"(?:med|til|om)\s+[^,;.!?]+?\s+(?:kreves|er\s+(?:nødvendig|påkrevd))\b)",
        item, flags=re.IGNORECASE,
    )
    if len(clauses) == 1 and re.search(
        _NEGATED_QUALIFICATION, item, re.IGNORECASE
    ):
        parts = re.split(
            r"\s+og\s+(?=[\w.+#/-]+(?:\s+[\w.+#/-]+)*\s+"
            r"(?:kreves|er\s+(?:nødvendig|påkrevd|obligatorisk"
            r"|et\s+(?:absolutt\s+)?krav))\b)",
            item, maxsplit=1, flags=re.IGNORECASE,
        )
        if len(parts) == 2 and re.search(
            _NEGATED_QUALIFICATION, parts[0], re.IGNORECASE
        ):
            clauses = parts
    if len(clauses) > 1 and any(
        re.search(_NEGATED_QUALIFICATION, clause, re.IGNORECASE)
        for clause in clauses
    ) and any(
        not re.search(_NEGATED_QUALIFICATION, clause, re.IGNORECASE)
        and _qualification_required(clause, context) is True
        and not re.search(_UNCERTAIN_QUALIFICATION, clause, re.IGNORECASE)
        for clause in clauses
    ):
        yield item, True
        for clause in clauses:
            clause = clause.strip(" ,")
            if (
                clause
                and not re.search(_NEGATED_QUALIFICATION, clause, re.IGNORECASE)
                and _qualification_required(clause, context) is False
            ):
                yield clause, False
        return

    for clause in clauses:
        clause = clause.strip(" ,")
        if not clause:
            continue
        if _conditional_role_requirement(clause):
            yield clause, None
        elif re.search(_UNCERTAIN_QUALIFICATION, clause, re.IGNORECASE):
            yield clause, None
        elif re.search(_NEGATED_QUALIFICATION, clause, re.IGNORECASE):
            affirmative = re.sub(_NEGATED_QUALIFICATION, " ", clause, flags=re.IGNORECASE)
            if re.search(_REQUIRED_QUALIFICATION, affirmative, re.IGNORECASE) or re.search(
                r"\bog\s+(?:erfaring|kjennskap|kunnskap)\b", clause, re.IGNORECASE
            ):
                yield clause, None
        else:
            yield clause, _qualification_required(clause, context)


def _html_qualification_items(
    section: str, *, default: bool | None, carry_context: bool = False
):
    if not re.search(r"<ul\b", section, flags=re.IGNORECASE):
        first_item = re.search(r"<li\b", section, flags=re.IGNORECASE)
        if first_item:
            section = section[:first_item.start()] + "<ul>" + section[first_item.start():] + "</ul>"
    previous_end = 0
    context_required = default
    for match in re.finditer(
        r"<ul[^>]*>(.*?)</ul>", section, flags=re.IGNORECASE | re.DOTALL
    ):
        context = " ".join(
            html.unescape(re.sub(r"<[^>]+>", " ", section[previous_end:match.start()])).split()
        )
        previous_end = match.end()
        context_required = _qualification_context(
            context, context_required if carry_context else default
        )
        for item in re.findall(
            r"<li[^>]*>(.*?)</li>", match.group(1), flags=re.IGNORECASE | re.DOTALL
        ):
            item = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", item)).split())
            if item:
                yield from _qualification_clauses(item, context_required)


def _append_example_skills(result: dict, item: str) -> None:
    examples = re.search(r"\bfor\s+eksempel\s+(.+)$", item, flags=re.IGNORECASE)
    if examples and not re.search(
        r"\b(?:ikke|ingen|uten|aldri)\b", item, re.IGNORECASE
    ):
        for skill in re.split(
            r"\s*,\s*|\s+og\s+|\s+eller\s+", examples.group(1),
            flags=re.IGNORECASE,
        ):
            skill = skill.strip().rstrip(".")
            if re.fullmatch(
                r"[A-Za-z][A-Za-z0-9.+#-]*"
                r"(?:\s+[A-Za-z][A-Za-z0-9.+#-]*){0,2}",
                skill,
            ):
                entry = {"skill": skill, "required": False}
                if entry not in result["requirements"]:
                    result["requirements"].append(entry)


def _extract_observed_list_sections(
    result: dict, description: str, *, nav: bool
) -> list[str]:
    if nav:
        tasks_heading = r"Arbeidsoppgaver"
        qualifications_heading = r"Kvalifikasjoner"
        level = "2"
    else:
        tasks_heading = r"Hva\s+skal\s+du\s+lære\s+og\s+jobbe\s+med\?"
        qualifications_heading = r"Hvem\s+ser\s+vi\s+etter\?"
        level = "3"

    def sections(heading: str):
        return re.finditer(
            rf"<h{level}[^>]*>\s*{heading}\s*</h{level}>"
            rf"(.*?)(?=<h{level}[^>]*>|$)",
            description,
            flags=re.IGNORECASE | re.DOTALL,
        )

    tasks = next(sections(tasks_heading), None)
    if tasks and not result.get("work_tasks"):
        task_section = tasks.group(1)
        if not nav:
            task_section = re.split(
                r"<p[^>]*>\s*<strong[^>]*>\s*Slik\s+blir\s+du\s+fulgt\s+opp"
                r"\s*</strong>\s*</p>",
                task_section,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
        task_items = [
            " ".join(html.unescape(re.sub(r"<[^>]+>", " ", item)).split())
            for item in re.findall(
                r"<li[^>]*>(.*?)</li>", task_section,
                flags=re.IGNORECASE | re.DOTALL,
            )
        ]
        if any(task_items):
            result["work_tasks"] = [item for item in task_items if item]

    unparsed = []
    for qualifications in sections(qualifications_heading):
        for item, required in _html_qualification_items(qualifications.group(1), default=None):
            if required is False:
                if item not in result["preferred"]:
                    result["preferred"].append(item)
            elif required is True:
                if item not in result["required"]:
                    _append_html_qualification(result, item)
                if re.match(r"erfaring\s+(?:med|fra)\b", item, flags=re.IGNORECASE):
                    unparsed.append(item)
                _append_example_skills(result, item)
            else:
                unparsed.append(item)

    if not nav and result["required"]:
        for paragraph in re.findall(
            r"<p[^>]*>(.*?)</p>", description, flags=re.IGNORECASE | re.DOTALL
        ):
            paragraph = " ".join(
                html.unescape(re.sub(r"<[^>]+>", " ", paragraph)).split()
            )
            if re.search(
                r"\bsikkerhetsklarering\b", paragraph, re.IGNORECASE
            ) and re.search(
                r"\bdu\s+må\s+(?:derfor\s+)?være\s+innstilt\s+på"
                r"\s+å\s+kunne\s+klareres\b",
                paragraph, re.IGNORECASE,
            ):
                unparsed.append(paragraph)

    return unparsed


def structure_job_advertisement(text: str, *, nav_fragment: bool = False) -> dict:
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
    finn_bold_qualifications = set()
    finn_experience_requirements = []
    unclassified_qualifications = []

    job_posting = _extract_json_ld_job_posting(text)
    nav_advertisement = (
        _extract_nav_html_advertisement(text, allow_fragment=nav_fragment)
        if job_posting is None else None
    )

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

                qualifications_matches = re.finditer(
                    r"<h3[^>]*>\s*Kvalifikasjoner\s*</h3>"
                    r"(.*?)"
                    r"(?=<h3[^>]*>|$)",
                    description,
                    flags=re.IGNORECASE | re.DOTALL,
                )

                for qualifications_match in qualifications_matches:
                    for item, required in _html_qualification_items(
                        qualifications_match.group(1), default=True, carry_context=True
                    ):
                        if required is True:
                            if item not in result["required"]:
                                _append_html_qualification(result, item)
                        elif required is False:
                            if item not in result["preferred"]:
                                result["preferred"].append(item)
                        else:
                            unclassified_qualifications.append(item)

                bold_sections = list(re.finditer(
                    r"<p[^>]*>\s*<strong[^>]*>\s*"
                    r"([^<]+?)\s*</strong>\s*</p>",
                    description,
                    flags=re.IGNORECASE | re.DOTALL,
                ))
                for index, heading in enumerate(bold_sections):
                    section_name = " ".join(heading.group(1).split()).casefold()
                    end = (
                        bold_sections[index + 1].start()
                        if index + 1 < len(bold_sections)
                        else len(description)
                    )
                    next_heading = re.search(
                        r"<h[23]\b", description[heading.end():end], re.IGNORECASE
                    )
                    if next_heading:
                        end = heading.end() + next_heading.start()
                    section = description[heading.end():end]
                    if section_name == "arbeidsoppgaver" and not result.get("work_tasks"):
                        tasks = [
                            " ".join(html.unescape(re.sub(r"<[^>]+>", "", item)).split())
                            for item in re.findall(
                                r"<li[^>]*>(.*?)</li>", section,
                                flags=re.IGNORECASE | re.DOTALL,
                            )
                        ]
                        if any(tasks):
                            result["work_tasks"] = [task for task in tasks if task]
                    elif section_name == "faglige kvalifikasjoner":
                        for item, required in _html_qualification_items(
                            section, default=True, carry_context=True
                        ):
                            if required is True:
                                finn_bold_qualifications.add(item)
                                if item not in result["required"]:
                                    _append_html_qualification(result, item, allow_competence=True)
                                if re.match(
                                    r"(?:(?:God|Solid|Praktisk)\s+)?erfaring\s+"
                                    r"(?:med|fra)\s+(?!eller\s+kjennskap\s+til\b)",
                                    item, flags=re.IGNORECASE,
                                ):
                                    finn_experience_requirements.append(item)
                            elif required is False:
                                if item not in result["preferred"]:
                                    result["preferred"].append(item)
                                if re.match(r"SQL-databaser\b", item, re.IGNORECASE) and not re.search(
                                    r"\b(?:ikke|uten|ingen)\b", item, re.IGNORECASE
                                ):
                                    result["requirements"].append(
                                        {"skill": "SQL", "required": False}
                                    )
                            else:
                                unclassified_qualifications.append(item)

                if result["required"] and any(
                    " ".join(heading.group(1).split()).casefold()
                    == "faglige kvalifikasjoner"
                    for heading in bold_sections
                ):
                    for paragraph in re.findall(
                        r"<p[^>]*>(.*?)</p>", description,
                        flags=re.IGNORECASE | re.DOTALL,
                    ):
                        paragraph_text = " ".join(
                            html.unescape(re.sub(r"<[^>]+>", "", paragraph)).split()
                        )
                        for sentence in re.split(r"(?<=[.!?])\s+", paragraph_text):
                            if re.search(
                                r"\bmå\s+(?:du\s+)?(?:kunne\s+)?sikkerhetsklareres\b",
                                sentence, flags=re.IGNORECASE,
                            ) and sentence not in result["required"]:
                                result["required"].append(sentence)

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

    if job_posting:
        description = job_posting.get("description")
        observed_description = html.unescape(description) if isinstance(description, str) else ""
    else:
        observed_description = text
    observed_unparsed = (
        []
        if nav_advertisement is not None
        else _extract_observed_list_sections(
            result, observed_description, nav=job_posting is None
        )
    )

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

    if nav_advertisement is not None:
        if nav_advertisement["requirements_coverage_uncertain"]:
            result["requirements_coverage_uncertain"] = (
                nav_advertisement["requirements_coverage_uncertain"]
            )
        if nav_advertisement["incomplete_qualifications"]:
            unclassified_qualifications.append(
                "Ufullstendig HTML i kvalifikasjoner krever manuell vurdering."
            )
        for heading in nav_advertisement["uncertain_qualification_headings"]:
            unclassified_qualifications.append(
                f"Uavklart overskriftskontekst: {heading}"
            )
        for field in ("position", "company", "location", "deadline"):
            if nav_advertisement[field]:
                result[field] = nav_advertisement[field]
        if nav_advertisement["work_tasks"]:
            result["work_tasks"] = nav_advertisement["work_tasks"]

        for section in nav_advertisement["qualification_sections"]:
            default_context = _qualification_context(section["heading"], None)
            for item, context in section["items"]:
                context_required = _qualification_context(
                    context, default_context
                )
                for requirement_text, required in _qualification_clauses(
                    item, context_required
                ):
                    if required is False:
                        if requirement_text not in result["preferred"]:
                            result["preferred"].append(requirement_text)
                    elif required is True:
                        _append_html_qualification(result, requirement_text)
                        _append_example_skills(result, requirement_text)
                    elif _NEW_GRADUATES.fullmatch(requirement_text):
                        _append_html_qualification(result, requirement_text)
                    else:
                        unclassified_qualifications.append(requirement_text)

            pending_text = " ".join(section["pending_context"]).strip()
            if pending_text and _qualification_context(pending_text, None) is None:
                for requirement_text, required in _qualification_clauses(
                    pending_text, default_context
                ):
                    if required is False:
                        if requirement_text not in result["preferred"]:
                            result["preferred"].append(requirement_text)
                    elif required is True:
                        _append_html_qualification(result, requirement_text)
                    else:
                        unclassified_qualifications.append(requirement_text)

        personal_attributes = []
        for section in nav_advertisement["personal_attribute_sections"]:
            for source_text in section["items"]:
                clauses = list(_qualification_clauses(source_text, None))
                if not clauses:
                    clauses = [(source_text, None)]
                for clause_text, required in clauses:
                    personal_attributes.append({
                        "section": section["heading"],
                        "source_text": source_text,
                        "clause_text": clause_text,
                        "required": required,
                    })
                    if required is False:
                        if clause_text not in result["preferred"]:
                            result["preferred"].append(clause_text)
                    elif required is True:
                        _append_html_qualification(result, clause_text)
        if personal_attributes:
            result["personal_attributes"] = personal_attributes

    in_qualifications = False
    in_work_tasks = False
    qualification_context = True

    for line in lines:
        if line == "Arbeidsoppgaver:":
            in_work_tasks = True
            in_qualifications = False
            continue

        if line == "Kvalifikasjoner:":
            in_qualifications = True
            in_work_tasks = False
            qualification_context = True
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
            for requirement_text, required in _qualification_clauses(
                line[2:].strip(), qualification_context
            ):
                if required is False:
                    result["preferred"].append(requirement_text)
                    continue
                if required is None:
                    unclassified_qualifications.append(requirement_text)
                    continue

                experience_range_match = re.match(
                    r"Minimum (\d+)-(\d+) års erfaring med (.+)$",
                    requirement_text,
                    flags=re.IGNORECASE,
                )

                if experience_range_match:
                    result["requirements"].append(
                        {
                            "skill": _clean_skill(experience_range_match.group(3)),
                            "minimum_years": int(experience_range_match.group(1)),
                            "maximum_years": int(experience_range_match.group(2)),
                            "required": True,
                        }
                    )

                _append_html_qualification(result, requirement_text)
                _append_english_experience_requirement(result, requirement_text)

            continue

        if in_qualifications:
            qualification_context = _qualification_context(line, qualification_context)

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
        qualification_context = True

        for line in lines:
            if line == 'text "Kvalifikasjoner"':
                in_qualifications = True
                qualification_context = True
                continue

            if not in_qualifications:
                continue

            if line == "heading":
                in_qualifications = False
                qualification_item = False
                continue

            if line == "list_item":
                qualification_item = True
                continue

            if qualification_item:
                match = re.fullmatch(
                    r'text "(.+)"',
                    line,
                )

                if match:
                    for requirement_text, required in _qualification_clauses(
                        match.group(1), qualification_context
                    ):
                        if required is False:
                            result["preferred"].append(requirement_text)
                        elif required is True:
                            _append_html_qualification(result, requirement_text)
                            _append_english_experience_requirement(result, requirement_text)
                        else:
                            unclassified_qualifications.append(requirement_text)
                    qualification_item = False
            else:
                match = re.fullmatch(r'text "(.+)"', line)
                if match:
                    qualification_context = _qualification_context(
                        match.group(1), qualification_context
                    )

    clearance_source = (
        nav_advertisement["visible_text"]
        if nav_advertisement is not None
        else observed_description
    )
    clearance_text = re.sub(
        r"</?(?:p|li|br|h[1-6])\b[^>]*>", "\n", clearance_source,
        flags=re.IGNORECASE,
    )
    clearance_text = html.unescape(re.sub(r"<[^>]+>", " ", clearance_text))
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", clearance_text):
        sentence = " ".join(sentence.split())
        snapshot_text = re.fullmatch(r'text "(.+)"', sentence)
        if snapshot_text:
            sentence = snapshot_text.group(1)
        elif sentence.startswith("- "):
            sentence = sentence[2:].strip()
        for clause, required in _qualification_clauses(sentence, None):
            if re.search(
                r"\b(?:må\s+(?:du\s+)?(?:kunne\s+)?"
                r"(?:sikkerhetsklareres|bli\s+sikkerhetsklarert|autoriseres)"
                r"|krever\s+sikkerhetsklarering"
                r"|forutsetter\s+sikkerhetsklarering|sikkerhetsklarering\s+kreves"
                r"|kan\s+kreve\s+sikkerhetsklarering"
                r"|kan\s+bli\s+krav\s+om\s+sikkerhetsklarering"
                r"|kan\s+(?:på\s+et\s+senere\s+tidspunkt\s+)?"
                r"bli\s+underlagt\s+krav\s+om\s+sikkerhetsklarering"
                r"|må\s+(?:derfor\s+)?være\s+innstilt\s+på\s+å\s+kunne\s+klareres"
                r"|sikkerhetsklarering\s+kan\s+(?:kreves|være\s+påkrevd)"
                r"|sikkerhetsklarering\s+er\s+(?:nødvendig|påkrevd))\b",
                clause, flags=re.IGNORECASE,
            ):
                if required is True and clause not in result["required"]:
                    result["required"].append(clause)
                elif required is None and clause not in unclassified_qualifications:
                    unclassified_qualifications.append(clause)

    conditional_requirements = []
    conditional_sources = set()
    remaining_unclassified = []
    for item in unclassified_qualifications:
        conditional = (
            _conditional_role_requirement(item)
            or _conditional_security_requirement(item)
        )
        if conditional:
            conditional["source_text"] = item
            conditional_sources.add(item)
            if conditional not in conditional_requirements:
                conditional_requirements.append(conditional)
        else:
            remaining_unclassified.append(item)

    observed_unparsed_items = []
    for item in observed_unparsed:
        if not any(source in item for source in conditional_sources):
            observed_unparsed_items.append(item)
            continue
        observed_unparsed_items.extend(
            clause.strip()
            for clause in re.split(r"(?<=[.!?])\s+", item)
            if clause.strip() and clause.strip() not in conditional_sources
        )

    unparsed = list(dict.fromkeys(
        finn_experience_requirements
        + observed_unparsed_items
        + remaining_unclassified
    ))
    groups = []
    for requirement in result["required"]:
        group = _education_experience_group(requirement)
        if group:
            if group not in groups:
                groups.append(group)
            unparsed = [item for item in unparsed if item != requirement]
            continue
        if re.match(
            r"(?:(?:God|Solid|Praktisk)\s+)?erfaring\s+"
            r"(?:med|fra)\s+(?!eller\s+kjennskap\s+til\b)",
            requirement, flags=re.IGNORECASE,
        ) and requirement not in unparsed:
            unparsed.append(requirement)
        if _NEW_GRADUATES.fullmatch(requirement):
            continue
        parsed = {"required": [], "requirements": []}
        _append_html_qualification(
            parsed, requirement, allow_competence=requirement in finn_bold_qualifications
        )
        _append_english_experience_requirement(parsed, requirement)
        if not parsed["requirements"] and not re.fullmatch(
            r"Minimum\s+\d+-\d+\s+års\s+erfaring\s+med\s+.+",
            requirement,
            flags=re.IGNORECASE,
        ):
            if requirement not in unparsed:
                unparsed.append(requirement)
    if unparsed:
        result["unparsed_required"] = unparsed
    if groups:
        result["qualification_groups"] = groups
    if conditional_requirements:
        result["conditional_requirements"] = conditional_requirements

    return result
